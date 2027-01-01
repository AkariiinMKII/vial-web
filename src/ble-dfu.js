// SPDX-License-Identifier: GPL-2.0-or-later
// AKT v1. USB HID and Web Bluetooth carry the same SMP upload.
const MiniMiDfu = (() => {
    const TRIAL_MANAGEMENT = 1 << 26, BLE_DFU = 1 << 25, BATTERY = 1 << 3;
    const SERVICE = "8d53dc1d-1db7-4cd3-868b-8a527460aa84";
    const SMP = "da2e7828-fbce-4e01-ae9e-261174997c48";
    const WINDOW = "64ea228d-44e9-403e-a4c1-971075141c3e";
    const MAX_SIZE = 0x5f000;
    const CHUNK = 128;
    const reconnectMs = 60000;
    // The first SMP write can erase a previous image before acknowledging
    // any data. On nRF52840 this also stalls concurrent HID status replies.
    let preparingSlot = false;
    function responseTimeout(normalMs) {
        return preparingSlot ? 30000 : normalMs;
    }
    const text = new TextEncoder();
    const AKT_HEADER = [0x08, ...text.encode("AKT"), 1];
    const DFU_TESTING = 4, DFU_TRIAL_NO_POWER = 11;

    function isAktReport(data) {
        return data.length === 32 && AKT_HEADER.every((value, index) => data[index] === value);
    }

    const OFF = text.encode("off");
    const LEN = text.encode("len");
    const DATA = text.encode("data");

    function requireValid(ok, message) {
        if (!ok) throw new Error(message);
    }

    // Check the signed package structure and payload digest. MCUboot verifies
    // the actual signing key and signature before running a trial.
    async function readImage(file, target) {
        const invalid = "The firmware file is incomplete or damaged.";
        requireValid(file && file.size > 516, "The file is too small to contain signed firmware.");
        requireValid(file.size <= MAX_SIZE, `The firmware exceeds the ${MAX_SIZE / 1024} KiB limit.`);
        let bytes;
        try {
            bytes = new Uint8Array(await file.arrayBuffer());
        } catch {
            throw new Error("Vial could not open this firmware file.");
        }
        const view = new DataView(bytes.buffer);
        const u16 = offset => view.getUint16(offset, true);
        const u32 = offset => view.getUint32(offset, true);
        const end = 512 + u32(12);
        requireValid(u32(0) === 0x96f3b83d && u16(8) === 512 && !u16(10) && !u32(16),
            "This file does not use a supported MCUboot format.");
        requireValid(end + 4 <= bytes.length && u16(end) === 0x6907 && end + u16(end + 2) === bytes.length, invalid);
        const fields = new Map();
        for (let i = end + 4; i < bytes.length;) {
            requireValid(i + 4 <= bytes.length, invalid);
            const type = u16(i), length = u16(i + 2);
            i += 4;
            requireValid(!fields.has(type) && i + length <= bytes.length, invalid);
            fields.set(type, bytes.subarray(i, i + length));
            i += length;
        }
        requireValid(fields.get(1)?.length === 32 && fields.get(0x10)?.length === 32
            && fields.get(0x22)?.length > 0, "The firmware is missing required signing information.");
        let hash;
        try {
            hash = new Uint8Array(await crypto.subtle.digest("SHA-256", bytes.subarray(0, end)));
        } catch {
            throw new Error("The browser could not calculate the firmware checksum.");
        }
        requireValid(hash.every((v, i) => fields.get(0x10)[i] === v),
            "The firmware contents do not match the stored checksum.");
        // A matching loader fingerprint catches wrong-board files before slot erase.
        // MCUboot still verifies the signature independently on the keyboard.
        requireValid(/^[0-9a-f]{32}$/.test(target) && !/^0+$/.test(target),
            "The keyboard did not report a valid update target.");
        const prefix = Uint8Array.from(target.match(/../g), pair => parseInt(pair, 16));
        const body = bytes.subarray(512, end);
        let offset = body.indexOf(prefix[0]);
        while (offset >= 0 && !prefix.every((byte, i) => body[offset + i] === byte))
            offset = body.indexOf(prefix[0], offset + 1);
        requireValid(offset >= 0, "This firmware does not match the keyboard’s bootloader.");
        return bytes;
    }

    // SMP v1, image upload only. One definite-length CBOR map per request.
    function packet(bytes, offset, sequence) {
        const data = bytes.subarray(offset, offset + CHUNK);
        const uint = n => [0x1a, n >>> 24, n >>> 16, n >>> 8, n];
        const body = [offset ? 0xa2 : 0xa3, 0x63, ...OFF, ...uint(offset)];
        if (!offset) body.push(0x63, ...LEN, ...uint(bytes.length));
        body.push(0x64, ...DATA, 0x58, data.length, ...data);
        return Uint8Array.of(2, 0, 0, body.length, 0, 1, sequence, 1, ...body);
    }

    function checkReply(view, sequence, next) {
        const error = "Upload rejected or unexpected response. Check the image version, host and time left.";
        requireValid(view.byteLength >= 14 && view.getUint16(0) === 0x0300 &&
            view.getUint16(2) === view.byteLength - 8 && view.getUint16(4) === 1 &&
            view.getUint8(6) === sequence && view.getUint8(7) === 1, error);
        // The pinned build returns only {"off": next}. Reject errors and partial acknowledgements.
        const map = view.getUint8(8);
        requireValid((map === 0xa1 || map === 0xbf) && view.getUint8(9) === 0x63
            && OFF.every((b, i) => view.getUint8(10 + i) === b), error);
        const tag = view.getUint8(13);
        const size = tag < 24 ? 0 : tag === 24 ? 1 : tag === 25 ? 2 : tag === 26 ? 4 : -1;
        requireValid(size >= 0 && view.byteLength === 14 + size + (map === 0xbf ? 1 : 0)
            && (map !== 0xbf || view.getUint8(14 + size) === 0xff), error);
        let offset = size ? 0 : tag;
        for (let i = 0; i < size; i++) offset = offset * 256 + view.getUint8(14 + i);
        requireValid(offset === next, error);
    }

    function exchange(characteristic, request, next, signal) {
        return new Promise((resolve, reject) => {
            const timer = setTimeout(() => finish(new Error("Keyboard response timed out.")), responseTimeout(10000));
            const abort = () => finish(new Error("Transfer stopped. Check the keyboard before retrying."));
            function finish(error) {
                clearTimeout(timer);
                signal.removeEventListener("abort", abort);
                characteristic.removeEventListener("characteristicvaluechanged", receive);
                if (error) reject(error);
                else resolve();
            }
            function receive(event) {
                try {
                    checkReply(event.target.value, request[6], next);
                    finish();
                } catch (error) {
                    finish(error);
                }
            }
            signal.addEventListener("abort", abort);
            characteristic.addEventListener("characteristicvaluechanged", receive);
            characteristic.writeValueWithoutResponse(request).catch(finish);
        });
    }

    // Only definitive failures end selection. Transport errors before the
    // first write can be retried while the keyboard still accepts uploads.
    class UploadUnavailable extends Error {}

    async function upload(server, windowId, bytes, progress, signal, onStart = () => {}) {
        let service;
        try {
            service = await server.getPrimaryService(SERVICE);
        } catch (error) {
            if (error.name !== "NotFoundError") throw error;
            // A browser lookup can fail while the keyboard still accepts uploads.
            throw new Error("BLE update service not found. No image sent. Try again or reconnect the keyboard.");
        }
        const id = await (await service.getCharacteristic(WINDOW)).readValue();
        let hex = "";
        for (let i = 0; i < id.byteLength; i++) hex += id.getUint8(i).toString(16).padStart(2, "0");
        requireValid(hex.length === 16 && hex === windowId, "Wrong keyboard or expired window. No data sent.");
        const smp = await service.getCharacteristic(SMP);
        await smp.startNotifications();
        try {
            signal.throwIfAborted();
            onStart();
            await transfer(bytes, progress, signal, (request, next) => exchange(smp, request, next, signal));
        } finally {
            await smp.stopNotifications().catch(() => {});
        }
    }

    async function transfer(bytes, progress, signal, exchangePacket) {
        for (let offset = 0; offset < bytes.length; offset += CHUNK) {
            signal.throwIfAborted();
            const next = Math.min(offset + CHUNK, bytes.length);
            preparingSlot = offset === 0;
            try {
                await exchangePacket(packet(bytes, offset, offset / CHUNK), next);
            } finally {
                preparingSlot = false;
            }
            progress(next / bytes.length);
        }
    }

    let hidSequence = 0;
    // Bind the click to this window before uploading. The OS Bluetooth
    // picker must open on the same user gesture, without waiting for HID.
    async function beginUpload(send, windowId) {
        const request = new Uint8Array(32);
        const id = windowId.match(/../g).map(pair => parseInt(pair, 16));
        request.set([...AKT_HEADER, 13, hidSequence++, 255, ...id]);
        const reply = await send(request);
        requireValid(reply.length === 32 && reply[7] !== 255 &&
            request.subarray(0, 7).every((b, i) => reply[i] === b),
            "Vial could not verify upload authorization.");
        if (reply[7] !== 0) throw new UploadUnavailable("The keyboard denied upload authorization.");
    }

    // AKT 10 transports the same SMP packet through the existing 32-byte Vial HID endpoint.
    async function uploadUsb(send, windowId, bytes, progress, signal) {
        requireValid(/^[0-9a-f]{16}$/.test(windowId), "Invalid USB upload window.");
        const id = Uint8Array.from(windowId.match(/../g), pair => parseInt(pair, 16));
        const WAIT = 5, POLL = 255, FRAGMENT = 15;
        async function report(offset, fragment) {
            signal.throwIfAborted();
            const data = new Uint8Array(32);
            data.set([...AKT_HEADER, 10, hidSequence++, 255, ...id, offset]);
            if (fragment) data.set(fragment, 17);
            const reply = await send(data);
            requireValid(reply.length === 32 && data.subarray(0, 7).every((b, i) => reply[i] === b),
                "Unexpected USB report.");
            return reply;
        }
        const rejected = "USB upload rejected. Check the keyboard and open a new update window.";
        await transfer(bytes, progress, signal, async (request, next) => {
            for (let offset = 0; offset < request.length; offset += FRAGMENT) {
                const end = offset + FRAGMENT;
                const reply = await report(offset, request.subarray(offset, end));
                requireValid(reply[7] === (end >= request.length ? WAIT : 0), rejected);
            }
            const limit = performance.now() + responseTimeout(10000);
            while (performance.now() < limit) {
                const reply = await report(POLL);
                if (reply[7] === WAIT) {
                    await new Promise(resolve => setTimeout(resolve, 5));
                    continue;
                }
                requireValid(reply[7] === 0 && reply[8] <= 23, rejected);
                checkReply(new DataView(reply.buffer, reply.byteOffset + 9, reply[8]), request[6], next);
                return;
            }
            throw new Error("Keyboard response timed out.");
        });
    }

    const versionPattern = /^(\d+)\.(\d+)\.(\d+)\+(\d+)$/;
    // Match img_mgmt_vercmp, including the MCUboot build number.
    function checkVersion(bytes, installed, onVersion = () => {}) {
        const current = versionPattern.exec(installed);
        requireValid(current, "Vial could not read the installed firmware version.");
        const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
        const next = [bytes[20], bytes[21], view.getUint16(22, true), view.getUint32(24, true)];
        const label = next.slice(0, 3).join(".") + "+" + next[3];
        onVersion(label);
        const diff = next.findIndex((value, i) => value !== Number(current[i + 1]));
        requireValid(diff >= 0, "This firmware version is already installed.");
        requireValid(next[diff] > Number(current[diff + 1]), "This firmware is older than the installed version.");
        return label;
    }

    // Display metadata only. Never use a saved version to approve an update.
    const versionsKey = "minimi.dfu.versions";
    function showVersions(dialog, installed, selected) {
        const line = dialog.querySelector(".dfu-versions");
        line.hidden = !installed && !selected;
        if (line.hidden) {
            line.replaceChildren();
            return;
        }
        const previous = document.createElement("span");
        const next = document.createElement("span");
        previous.textContent = installed || "—";
        next.textContent = selected || "—";
        line.replaceChildren(previous, " → ", next);
    }

    function uploadedVersions(windowId) {
        try {
            const saved = JSON.parse(sessionStorage.getItem(versionsKey));
            if (windowId && saved?.windowId === windowId && versionPattern.test(saved.installed)
                    && versionPattern.test(saved.selected)) return saved;
        } catch { /* The running version is available without storage. */ }
        return {};
    }

    // Bind the post-restart confirmation to the tab that requested this trial.
    // Only the public window ID crosses the reboot in a status report.
    const receiptKey = "minimi.dfu.trial";
    function attachTrialReceipt(report) {
        // An explicit, fresh DFU authorization takes precedence over a saved receipt.
        if (report[5] !== 11 && report.subarray(16).some(Boolean)) return;
        const id = report.slice(8, 16).join("-");
        try {
            if (report[5] === 11) {
                const secret = Array.from(crypto.getRandomValues(new Uint8Array(16)));
                sessionStorage.setItem(receiptKey, JSON.stringify({id, secret}));
                report.set(secret, 16);
            } else {
                const receipt = JSON.parse(sessionStorage.getItem(receiptKey));
                if (receipt?.id === id && receipt.secret?.length === 16) report.set(receipt.secret, 16);
            }
        } catch {
            // Storage may be unavailable. A fresh unlock can authorize confirmation.
            report.fill(0, 16);
        }
    }

    function clearTrialReceipt() {
        try {
            sessionStorage.removeItem(receiptKey);
            sessionStorage.removeItem(versionsKey);
        } catch { /* Private browsing. */ }
    }

    // Only an acknowledged trial request may arm one automatic reconnect.
    const restartKey = "minimi.dfu.restart";
    function rememberRestart({vendorId, productId}) {
        try {
            const receipt = JSON.parse(sessionStorage.getItem(receiptKey));
            if (!receipt?.id) return;
            sessionStorage.setItem(restartKey, JSON.stringify({id: receipt.id, vendorId, productId, started: Date.now()}));
        } catch { /* Reconnect manually if storage is unavailable. */ }
    }

    function takeRestart() {
        try {
            const saved = JSON.parse(sessionStorage.getItem(restartKey));
            sessionStorage.removeItem(restartKey);
            const age = Date.now() - saved?.started;
            if (typeof saved?.id === "string" && saved.id && age >= 0 && age < reconnectMs &&
                    Number.isInteger(saved.vendorId) && Number.isInteger(saved.productId)) return saved;
        } catch { /* Ignore stale or unreadable state. */ }
        return null;
    }

    // A model name does not identify a particular keyboard. Read only the
    // firmware status and require the window ID from the just-completed upload.
    function matchesTrial(device, expected) {
        return new Promise(resolve => {
            const report = new Uint8Array(32);
            // Verify the Vial extension before issuing any AKT command on a new link.
            let identifying = true;
            report.set([0xfe, 0]);
            const finish = ok => {
                clearTimeout(timer);
                device.removeEventListener("inputreport", received);
                resolve(ok);
            };
            function received({data}) {
                if (data.byteLength !== 32) return;
                const bytes = new Uint8Array(data.buffer, data.byteOffset, data.byteLength);
                if (identifying) {
                    const flags = data.getUint32(20, true);
                    if (!AKT_HEADER.slice(1).every((v, i) => bytes[16 + i] === v) ||
                        !(flags & TRIAL_MANAGEMENT) || ((flags & BLE_DFU) && !(flags & BATTERY)) ||
                        !bytes.subarray(4, 12).some(Boolean)) return finish(false);
                    identifying = false;
                    report.set([...AKT_HEADER, 7, 0, 255]);
                    device.sendReport(0, report).catch(() => finish(false));
                    return;
                }
                if (!report.subarray(0, 7).every((v, i) => bytes[i] === v)) return;
                const trial = bytes[10] === DFU_TESTING || bytes[10] === DFU_TRIAL_NO_POWER;
                finish(bytes[7] === 0 && trial && bytes.slice(24).join("-") === expected);
            }
            const timer = setTimeout(() => finish(false), 1500);
            device.addEventListener("inputreport", received);
            device.sendReport(0, report).catch(() => finish(false));
        });
    }

    const titles = {
        unlock: "Unlock the keyboard",
        dfu_unlock: "Unlock",
        uf2_unlock: "Authorize USB bootloader access"
    };
    let phase = "idle";
    let transferring = false;
    let clock;
    let deadline = 0;
    const uploadPhase = () => phase === "upload_select";
    const uploadExpired = () => !uploadPhase() || (deadline !== null && performance.now() >= deadline);

    let currentDecision;
    function closeDecision(token) {
        if (!currentDecision || (token !== undefined && token !== currentDecision.token)) return;
        clearInterval(currentDecision.timer);
        if (currentDecision.recovery) {
            phase = "idle";
            delete currentDecision.dialog.dataset.authorized;
            currentDecision.dialog.querySelector(".primary").hidden = true;
        }
        currentDecision.dialog.close();
        currentDecision = null;
    }

    function setStep(dialog, step, title) {
        dialog.dataset.step = step;
        const steps = dialog.querySelector(".dfu-steps");
        steps.setAttribute("aria-label", "Step " + step + " of 4");
        Array.from(steps.children).forEach((item, i) => {
            if (i === step - 1) item.setAttribute("aria-current", "step");
            else item.removeAttribute("aria-current");
        });
        dialog.querySelector("h3").textContent = title;
    }

    function prepareRestart(dialog, automatic, message) {
        clearInterval(clock);
        dialog.querySelector("time").textContent = "";
        dialog.querySelector("input").disabled = true;
        dialog.querySelector(".dfu-steps").hidden = false;
        const checklist = dialog.querySelector(".upload-checklist");
        const [slot, firmware, restart] = checklist.children;
        // Continue DFU can reopen this view after a cancelled countdown.
        setUploadStep(slot, "ready", "Ready");
        setUploadStep(firmware, "ready", "Done");
        restart.hidden = checklist.hidden = false;
        setUploadStep(restart, "active", "Pending");
        setUploadStatus(dialog.querySelector("output"), message);
        const bar = dialog.querySelector("progress");
        bar.ariaLabel = automatic ? "Restart countdown" : "Firmware upload progress";
        if (!automatic) {
            bar.max = 1;
            bar.value = 1;
        }
    }

    function confirmRecovery({token, title, description, detail, action, seconds}, done) {
        // The same modal stays open. A late Close during the last HID reply wins.
        const dialog = document.getElementById("dfu_hold");
        const cancel = dialog.querySelector(".close");
        const bar = dialog.querySelector("progress");
        if (phase !== "uf2_unlock" || !dialog.open || cancel.disabled || bar.value !== bar.max ||
            !Number.isFinite(seconds) || seconds <= 0) {
            if (phase === "uf2_unlock") prompt({stage: "idle"});
            done("cancel");
            return;
        }
        phase = "uf2_confirm";
        const active = currentDecision = {dialog, token, recovery: true};
        const expires = performance.now() + seconds * 1000;
        const finish = choice => {
            if (currentDecision !== active || !dialog.open) return;
            closeDecision(token);
            done(performance.now() >= expires ? "cancel" : choice);
        };
        dialog.dataset.authorized = "true";
        dialog.querySelector("h3").textContent = title;
        dialog.querySelector("#hold_help").textContent = description;
        dialog.querySelector("small").textContent = detail;
        const cue = dialog.querySelector("#unlock_action");
        bar.max = seconds;
        bar.ariaLabel = "UF2 authorization time remaining";
        const tick = () => {
            if (currentDecision !== active) return;
            const left = Math.max(0, (expires - performance.now()) / 1000);
            bar.value = left;
            if (!left) return finish("cancel");
            const text = "Authorized. Revoking in " + Math.ceil(left) + " s";
            if (cue.textContent !== text) cue.textContent = text;
        };
        active.timer = setInterval(tick, 100);
        tick();
        const restart = dialog.querySelector(".primary");
        restart.textContent = action;
        restart.hidden = false;
        restart.onclick = () => finish("accept");
        cancel.textContent = "Cancel";
        cancel.onclick = () => finish("cancel");
        dialog.oncancel = event => { event.preventDefault(); finish("cancel"); };
        cancel.focus();
    }

    function decision(content, done) {
        closeDecision();
        if (content.recovery) return confirmRecovery(content, done);
        const {token, step, title, description, detail, rollbackNote, action, warning, seconds,
               version, windowId, rollback, canReplace} = content;
        const restart = step === 3;
        const dialog = document.getElementById(restart ? "ble_dfu" : "dfu_decision");
        // Closing the upload before the keyboard confirms receipt cancels auto-restart.
        if (restart && seconds && (!dialog.open || dialog.dataset.completedWindow !== windowId)) {
            done("cancel");
            return;
        }
        const find = selector => dialog.querySelector(selector);
        const active = currentDecision = {dialog, token};
        setStep(dialog, step, title);
        const uploaded = uploadedVersions(windowId);
        const input = find("input"), proceed = find(".primary"), cancel = find(".close");
        const finish = choice => {
            if (currentDecision !== active || (choice === "accept" && warning && input.value !== warning)) return;
            closeDecision(token);
            done(choice);
        };
        if (restart) {
            if (!dialog.open) showVersions(dialog, version, uploaded.selected);
            prepareRestart(dialog, !!seconds, description + " " + detail);
            const discard = find(".discard");
            discard.hidden = false;
            discard.onclick = () => finish("discard");
            const replace = find(".replace");
            replace.hidden = !canReplace;
            replace.onclick = canReplace ? () => finish("replace") : null;
        } else {
            if (step === 4) showVersions(dialog, uploaded.installed, version);
            else showVersions(dialog);
            find(".description").textContent = description;
            find(".detail").textContent = detail;
            find(".rollback-note").textContent = rollbackNote;
            find("strong").hidden = input.hidden = !warning;
            find("strong").textContent = warning;
            input.value = "";
            input.oninput = () => { proceed.disabled = input.value !== warning; };
            input.onkeydown = warning ? event => {
                // Enter can also confirm an IME candidate.
                if (event.key !== "Enter" || event.isComposing || event.keyCode === 229) return;
                event.preventDefault();
                event.stopPropagation();
                if (event.repeat || currentDecision !== active || !dialog.open) return;
                if (!proceed.disabled && input.value === warning) proceed.click();
            } : null;
            const revert = find(".rollback");
            revert.hidden = step !== 4 || !rollback;
            revert.onclick = revert.hidden ? null : () => finish("rollback");
        }
        proceed.textContent = action;
        if (restart) proceed.hidden = false;
        proceed.disabled = !!warning;
        cancel.textContent = "Cancel";
        cancel.onclick = () => finish("cancel");
        dialog.oncancel = event => { event.preventDefault(); finish("cancel"); };
        proceed.onclick = () => finish("accept");
        const bar = find("progress");
        bar.hidden = !restart && !seconds;
        const showDecision = () => {
            if (currentDecision !== active) return;
            if (!dialog.open) dialog.showModal();
            (warning ? input : cancel).focus();
        };
        // Let the successful Release cue finish before the risk statement.
        if (releaseTimer !== undefined && warning) {
            document.getElementById("dfu_hold").addEventListener("close", showDecision, {once: true});
        } else {
            showDecision();
        }
        if (seconds) {
            // Both countdowns fill forward while the button shows time left.
            bar.max = seconds;
            const button = restart ? proceed : cancel;
            const counter = document.createElement("span");
            counter.textContent = seconds + " s";
            button.append(" ", counter);
            counter.style.width = counter.getBoundingClientRect().width + "px";
            const started = performance.now();
            const tick = () => {
                if (currentDecision !== active) return;
                const elapsed = Math.min(seconds, (performance.now() - started) / 1000);
                const text = Math.ceil(seconds - elapsed) + " s";
                if (counter.textContent !== text) counter.textContent = text;
                bar.value = elapsed;
                if (elapsed === seconds) finish(restart ? "accept" : "cancel");
            };
            active.timer = setInterval(tick, 100);
            tick();
        }
    }

    const holding = 1, blocked = 2;
    let holdFrame, releaseTimer;
    function unlockProgress(remaining, holdPhase = 0) {
        if (!Object.hasOwn(titles, phase)) return false;
        if (holdFrame !== undefined) {
            cancelAnimationFrame(holdFrame);
            holdFrame = undefined;
        }
        const dialog = document.getElementById("dfu_hold");
        const progress = dialog.querySelector("progress");
        if (remaining === null) {
            // Only the final keyboard acknowledgement can fill the bar.
            // Keep the cue visible briefly without holding up the worker.
            if (progress.value === progress.max) {
                dialog.querySelector(".close").disabled = true;
                releaseTimer = setTimeout(() => prompt({stage: "idle"}), 600);
            } else {
                prompt({stage: "idle"});
            }
            return true;
        }
        const releaseRequired = holdPhase === blocked;
        const action = dialog.querySelector("#unlock_action");
        const cue = releaseRequired || !remaining ? "Release" : holdPhase === holding ? "Keep holding" : "Press";
        if (action.textContent !== cue) action.textContent = cue;
        const help = dialog.querySelector("#hold_help");
        const instructions = releaseRequired
            ? "Release all keys before trying again."
            : dialog.querySelector(".unlock-keys").hidden
                ? "Press and hold the highlighted keys."
                : "Press and hold both blue keys beside the space bar.";
        if (help.textContent !== instructions) help.textContent = instructions;
        const target = releaseRequired ? 0 : progress.max - remaining;
        const from = progress.value;
        // Smooth confirmed samples only. Never extrapolate through a lost reply
        // or delay a reset, a key release or the final acknowledgement.
        if (remaining && target > from && typeof requestAnimationFrame === "function") {
            const start = performance.now();
            const draw = now => {
                if (!Object.hasOwn(titles, phase)) return;
                const ratio = Math.min(1, Math.max(0, now - start) / 100);
                progress.value = from + (target - from) * ratio;
                holdFrame = ratio < 1 ? requestAnimationFrame(draw) : undefined;
            };
            holdFrame = requestAnimationFrame(draw);
        } else {
            progress.value = target;
        }
        return true;
    }

    const uploadClosed = "The upload window is closed.";

    const discoveryFailed = "The keyboard’s BLE update service is unavailable.";

    function setUploadStatus(output, message, state = "") {
        output.className = state;
        output.textContent = message;
    }

    function setUploadStep(row, state, detail) {
        row.className = state;
        row.lastElementChild.textContent = detail;
    }

    function endUpload(dialog, message) {
        clearInterval(clock);
        dialog.querySelector("time").textContent = "";
        dialog.querySelector("input").disabled = true;
        const start = dialog.querySelector(".primary");
        start.disabled = start.hidden = true;
        dialog.querySelector(".close").textContent = "Close";
        setUploadStatus(dialog.querySelector("output"), message, "error");
    }

    function showUploadTime(dialog) {
        clearInterval(clock);
        const time = dialog.querySelector("time");
        const tick = () => {
            const left = Math.max(0, Math.ceil((deadline - performance.now()) / 1000));
            if (!left) {
                clearInterval(clock);
                time.textContent = "";
                if (dialog.open && !dialog.querySelector("input").disabled) endUpload(dialog, uploadClosed);
                return;
            }
            const remaining = Math.floor(left / 60) + ":" + String(left % 60).padStart(2, "0");
            time.textContent = remaining + " left to choose file and upload";
        };
        clock = setInterval(tick, 250);
        tick();
    }

    function prompt({stage, seconds, reference}) {
        const hold = document.getElementById("dfu_hold");
        const upload = document.getElementById("ble_dfu");
        if (currentDecision?.recovery) closeDecision();
        const changed = phase !== stage || releaseTimer !== undefined;
        phase = stage;
        clearInterval(clock);
        if (releaseTimer !== undefined) {
            clearTimeout(releaseTimer);
            releaseTimer = undefined;
        }
        if (changed) hold.close();
        const uploading = uploadPhase();
        if (!uploading) upload.querySelector("time").textContent = "";
        if (stage === "uploaded") {
            // Keep the upload dialog for the verified restart decision.
            if (upload.open && !upload.querySelector("input").disabled) upload.close();
            return;
        }
        if (stage === "idle" || stage === "no_service") {
            if (upload.open && !upload.querySelector("input").disabled) {
                endUpload(upload, stage === "no_service" ? discoveryFailed : uploadClosed);
            }
            return;
        }
        if (uploading) {
            deadline = performance.now() + seconds * 1000;
            // Zero means a transfer is in progress, not an expired selection.
            if (transferring || !seconds || (upload.open && upload.querySelector(".primary").hidden)) {
                upload.querySelector("time").textContent = "";
                return;
            }
            showUploadTime(upload);
            return;
        }
        if (!changed || !Object.hasOwn(titles, stage)) return;
        const layout = hold.querySelector(".unlock-layout");
        const fullLayout = !!reference;
        hold.querySelector(".unlock-keys").hidden = fullLayout;
        layout.hidden = !fullLayout;
        if (fullLayout) layout.src = "data:image/png;base64," + reference;
        else layout.removeAttribute("src");
        hold.querySelector("h3").textContent = titles[stage];
        hold.querySelector("small").textContent = {
            uf2_unlock: "Release both keys when the bar fills. The keyboard will wait for your confirmation.",
            dfu_unlock: "This authorizes only this update. Vial security settings stay unchanged.",
            unlock: "Unlock only on a trusted computer. Use Security → Lock when finished."
        }[stage];
        const close = hold.querySelector(".close");
        close.disabled = false;
        close.textContent = "Close";
        close.onclick = () => {
            close.disabled = true;
            close.textContent = "Cancelling…";
            _vialglue_cancel_unlock();
        };
        hold.oncancel = event => event.preventDefault();
        const bar = hold.querySelector("progress");
        bar.ariaLabel = "Unlock progress";
        bar.max = stage === "unlock" ? 50 : seconds * 1000;
        unlockProgress(bar.max);
        hold.showModal();
    }

    // Continue reopens the same keyboard window after the BLE picker closes.
    // Only a never-submitted selection may be discarded on dismissal.
    let submittedWindow;
    function show(windowId, installed, usb, send, notify, target) {
        requireValid(/^[0-9a-f]{16}$/.test(windowId), "Invalid upload window.");
        const dialog = document.getElementById("ble_dfu");
        if (dialog.open) return;
        const file = dialog.querySelector("input");
        const fileName = dialog.querySelector(".file-name");
        function showFileName(name = "or drag & drop here") {
            fileName.textContent = name;
            file.title = name;
        }
        const start = dialog.querySelector(".primary");
        const close = dialog.querySelector(".close");
        const status = dialog.querySelector("output");
        const checklist = dialog.querySelector(".upload-checklist");
        const [slot, firmware, restart] = checklist.children;
        checklist.hidden = true;
        for (const selector of [".discard", ".replace"]) {
            const button = dialog.querySelector(selector);
            button.hidden = true;
            button.onclick = null;
        }
        delete dialog.dataset.completedWindow;
        const showSelection = (version = "pending") => showVersions(dialog, installed, version);
        showSelection();
        const progress = dialog.querySelector("progress");
        setStep(dialog, 2, "Upload");
        progress.max = 1;
        progress.ariaLabel = "Firmware upload progress";
        start.textContent = "Upload";
        start.hidden = false;
        let controller;
        function dismiss() {
            if (controller) return controller.abort();
            dialog.close();
            if (submittedWindow !== windowId) notify("cancelled");
        }
        close.onclick = dismiss;
        dialog.oncancel = event => {
            event.preventDefault();
            dismiss();
        };
        close.textContent = "Cancel";
        file.value = "";
        showFileName();
        file.disabled = false;
        start.disabled = true;
        let image, selectedVersion;
        const zone = dialog.querySelector("label");
        const clearDrag = () => zone.classList.remove("dragging");
        // Suppress navigation across the modal, but accept files only inside the drop target.
        const acceptsDrop = event => dialog.open && !file.disabled && zone.contains(event.target) &&
            event.dataTransfer.types.includes("Files");
        dialog.ondragover = event => {
            event.preventDefault();
            const allowed = acceptsDrop(event);
            event.dataTransfer.dropEffect = allowed ? "copy" : "none";
            zone.classList.toggle("dragging", allowed);
        };
        dialog.ondragleave = event => {
            if (!zone.contains(event.relatedTarget)) clearDrag();
        };
        dialog.onclose = clearDrag;
        dialog.ondrop = event => {
            event.preventDefault();
            clearDrag();
            if (!acceptsDrop(event) || !event.dataTransfer.files.length) return;
            file.files = event.dataTransfer.files;
            file.dispatchEvent(new Event("change"));
        };
        file.onchange = async () => {
            if (!dialog.open || file.disabled) return;
            const selected = file.files[0];
            image = undefined;
            showSelection();
            start.disabled = true;
            progress.value = 0;
            if (file.files.length !== 1 || !/\.bin$/i.test(selected.name)) {
                const reason = file.files.length !== 1 ? "Vial can check only one firmware file at a time."
                    : "Firmware updates require a signed .bin file.";
                file.value = "";
                showFileName();
                setUploadStatus(status, reason, "error");
                return;
            }
            showFileName(selected.name);
            setUploadStatus(status, "Checking firmware…");
            try {
                const bytes = await readImage(selected, target);
                if (!dialog.open || file.disabled || file.files[0] !== selected) return;
                selectedVersion = checkVersion(bytes, installed, showSelection);
                image = bytes;
                setUploadStatus(status, "Ready to upload.", "ready");
                start.disabled = false;
            } catch (error) {
                if (dialog.open && !file.disabled && file.files[0] === selected) {
                    setUploadStatus(status, error.message, "error");
                }
            }
        };
        progress.value = 0;
        setUploadStatus(status, "");
        start.onclick = async () => {
            if (!dialog.open || start.disabled || !image || controller) return;
            if (uploadExpired()) {
                endUpload(dialog, uploadClosed);
                return;
            }
            // A cancelled Bluetooth chooser can be retried in the same window.
            const firstAttempt = submittedWindow !== windowId;
            submittedWindow = windowId;
            transferring = true;
            clearInterval(clock);
            dialog.querySelector("time").textContent = "";
            let stage = "picker", uploadedPercent;
            file.disabled = start.disabled = true;
            setUploadStatus(status, usb ? "Starting USB upload…" : "Waiting for Bluetooth selection…");
            close.textContent = "Stop";
            controller = new AbortController();
            try {
                const beginTransfer = () => {
                    stage = "transfer";
                    setUploadStep(slot, "active", "Preparing…");
                    setUploadStep(firmware, "pending", "Pending");
                    setUploadStep(restart, "pending", "Pending");
                    checklist.hidden = false;
                    setUploadStatus(status, usb ? "" : "Maintain sufficient charge.");
                };
                const update = fraction => {
                    // The first acknowledged chunk also confirms slot preparation.
                    progress.value = fraction;
                    const percent = Math.floor(fraction * 100);
                    if (percent === uploadedPercent) return;
                    if (uploadedPercent === undefined) setUploadStep(slot, "ready", "Ready");
                    uploadedPercent = percent;
                    setUploadStep(firmware, percent === 100 ? "ready" : "active", percent + "%");
                };
                const selectionDeadline = deadline;
                const started = beginUpload(send, windowId).then(() => {
                    // The keyboard replaces the selection timer on first acceptance.
                    // Wait for its next status instead of reusing or extending that timer.
                    if (!usb && firstAttempt && deadline === selectionDeadline) deadline = null;
                });
                if (usb) {
                    await started;
                    controller.signal.throwIfAborted();
                    beginTransfer();
                    await uploadUsb(send, windowId, image, update, controller.signal);
                } else {
                    // requestDevice needs a direct user gesture on the browser main thread.
                    const choice = navigator.bluetooth.requestDevice({
                        // A paired HID entry alone may have no usable GATT connection.
                        // Check the HID window ID over GATT before writing the first chunk.
                        filters: [{services: [SERVICE]}]
                    }).catch(async error => {
                        // An early chooser cancellation must not mask a refusal.
                        await started;
                        throw error;
                    });
                    const [device] = await Promise.all([choice, started]);
                    controller.signal.throwIfAborted();
                    stage = "connect";
                    setUploadStatus(status, "Connecting to the Bluetooth GATT service…");
                    const server = await device.gatt.connect();
                    controller.signal.throwIfAborted();
                    stage = "discovery";
                    setUploadStatus(status, "Checking the BLE update service and upload window…");
                    await upload(server, windowId, image, update, controller.signal, beginTransfer);
                }
                controller.signal.throwIfAborted();
                setUploadStatus(status, "Waiting for the keyboard to confirm receipt…");
                close.textContent = "Close";
                try {
                    sessionStorage.setItem(versionsKey, JSON.stringify({windowId, installed, selected: selectedVersion}));
                } catch { /* A missing display label must not interrupt DFU. */ }
                dialog.dataset.completedWindow = windowId;
                notify("completed");
            } catch (error) {
                if (stage === "transfer" && uploadedPercent !== 100) {
                    const failure = controller.signal.aborted ? "Stopped" : "Failed";
                    if (uploadedPercent === undefined) setUploadStep(slot, "error", failure);
                    else setUploadStep(firmware, "error", failure + " at " + uploadedPercent + "%");
                }
                const message = error.message || "Transfer stopped. Check the keyboard before retrying.";
                if (phase === "no_service") return endUpload(dialog, discoveryFailed);
                if (stage === "transfer" || error instanceof UploadUnavailable) return endUpload(dialog, message);
                if (uploadExpired()) return endUpload(dialog, uploadClosed);
                if (stage === "picker" && error.name === "NotFoundError") {
                    setUploadStatus(status, "No keyboard selected. Retry while the timer is running. If the list stays empty, check that the keyboard is advertising the DFU service.", "error");
                } else if (stage === "connect") {
                    setUploadStatus(status, "Bluetooth GATT connection failed. No image sent. " + error.message, "error");
                } else {
                    setUploadStatus(status, message, "error");
                }
                file.disabled = start.disabled = false;
                close.textContent = "Cancel";
                if (deadline !== null) showUploadTime(dialog);
            } finally {
                // Leave the OS-owned HID connection intact.
                transferring = false;
                controller = null;
            }
        };
        dialog.showModal();
    }

    return {isAktReport, prompt, unlockProgress, decision, closeDecision, show, upload, uploadUsb, readImage, checkVersion, checkReply, responseTimeout, reconnectMs,
            attachTrialReceipt, clearTrialReceipt, rememberRestart, takeRestart, matchesTrial};
})();

if (typeof module !== "undefined") module.exports = MiniMiDfu;
