// SPDX-License-Identifier: GPL-2.0-or-later
// MiniMi++ only. USB HID and Web Bluetooth carry the same SMP upload.
const MiniMiDfu = (() => {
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
    const OFF = text.encode("off");
    const LEN = text.encode("len");
    const DATA = text.encode("data");

    function requireValid(ok, message) {
        if (!ok) throw new Error(message);
    }

    // Check the signed package structure and payload digest. MCUboot verifies
    // the actual signing key and signature before running a trial.
    async function readImage(file) {
        const invalid = "Choose a MiniMi++ signed MCUboot .bin file.";
        requireValid(file && file.size > 516 && file.size <= MAX_SIZE, invalid);
        const bytes = new Uint8Array(await file.arrayBuffer());
        const view = new DataView(bytes.buffer);
        const u16 = offset => view.getUint16(offset, true);
        const u32 = offset => view.getUint32(offset, true);
        const end = 512 + u32(12);
        requireValid(u32(0) === 0x96f3b83d && u16(8) === 512 && !u16(10) && !u32(16)
            && end + 4 <= bytes.length && u16(end) === 0x6907 && end + u16(end + 2) === bytes.length, invalid);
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
            && fields.get(0x22)?.length > 0, invalid);
        const hash = new Uint8Array(await crypto.subtle.digest("SHA-256", bytes.subarray(0, end)));
        requireValid(hash.every((v, i) => fields.get(0x10)[i] === v), "Image digest mismatch.");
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

    async function upload(server, windowId, bytes, progress, signal, onStart = () => {}) {
        let service;
        try {
            service = await server.getPrimaryService(SERVICE);
        } catch (error) {
            if (error.name !== "NotFoundError") throw error;
            throw new Error("BLE update service not found. No image sent. Check the installed firmware and reconnect.");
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
        request.set([8, 0, 77, 80, 7, 13, hidSequence++, 255, ...id]);
        const reply = await send(request);
        requireValid(reply.length === 32 && reply[7] === 0 &&
            request.subarray(0, 7).every((b, i) => reply[i] === b),
            "Upload authorization expired. Check the keyboard and start again.");
    }

    // MP 10 transports the same SMP packet through the existing 32-byte Vial HID endpoint.
    async function uploadUsb(send, windowId, bytes, progress, signal) {
        requireValid(/^[0-9a-f]{16}$/.test(windowId), "Invalid USB upload window.");
        const id = Uint8Array.from(windowId.match(/../g), pair => parseInt(pair, 16));
        const WAIT = 5, POLL = 255, FRAGMENT = 15;
        async function report(offset, fragment) {
            signal.throwIfAborted();
            const data = new Uint8Array(32);
            data.set([8, 0, 77, 80, 7, 10, hidSequence++, 255, ...id, offset]);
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
        requireValid(current, "Cannot read the installed firmware version. Reconnect and try again.");
        const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
        const next = [bytes[20], bytes[21], view.getUint16(22, true), view.getUint32(24, true)];
        const label = next.slice(0, 3).join(".") + "+" + next[3];
        onVersion(label);
        const diff = next.findIndex((value, i) => value !== Number(current[i + 1]));
        requireValid(diff >= 0 && next[diff] > Number(current[diff + 1]),
            "Choose a newer firmware image.");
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

    function showReconnectVersions(container, trialId) {
        // Trial receipts store the same eight window bytes as decimal components.
        const windowId = trialId.split("-").map(byte => Number(byte).toString(16).padStart(2, "0")).join("");
        const {installed, selected} = uploadedVersions(windowId);
        showVersions(container, installed, selected);
    }

    // Bind the post-restart confirmation to the tab that requested this trial.
    // Only the public window ID crosses the reboot in a status report.
    const receiptKey = "minimi.dfu.trial";
    function attachTrialReceipt(report) {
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
            // Storage may be unavailable. A fresh Vial unlock can authorize confirmation.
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
    function rememberRestart() {
        try {
            const receipt = JSON.parse(sessionStorage.getItem(receiptKey));
            if (!receipt?.id) return;
            sessionStorage.setItem(restartKey, JSON.stringify({id: receipt.id, started: Date.now()}));
        } catch { /* Reconnect manually if storage is unavailable. */ }
    }

    function takeRestart() {
        try {
            const saved = JSON.parse(sessionStorage.getItem(restartKey));
            sessionStorage.removeItem(restartKey);
            const age = Date.now() - saved?.started;
            if (typeof saved?.id === "string" && saved.id && age >= 0 && age < reconnectMs) return saved;
        } catch { /* Ignore stale or unreadable state. */ }
        return null;
    }

    // A model name does not identify a particular keyboard. Read only the
    // firmware status and require the window ID from the just-completed upload.
    function matchesTrial(device, expected) {
        return new Promise(resolve => {
            const report = new Uint8Array(32);
            report.set([8, 0, 77, 80, 7, 7, 0, 255]);
            const finish = ok => {
                clearTimeout(timer);
                device.removeEventListener("inputreport", received);
                resolve(ok);
            };
            function received({data}) {
                if (data.byteLength !== 32) return;
                const bytes = new Uint8Array(data.buffer, data.byteOffset, data.byteLength);
                if (!report.subarray(0, 7).every((v, i) => bytes[i] === v)) return;
                finish(bytes[7] === 0 && [4, 5].includes(bytes[8]) && bytes[9] === 2 &&
                       bytes[12] === 5 && bytes.slice(24).join("-") === expected);
            }
            const timer = setTimeout(() => finish(false), 1500);
            device.addEventListener("inputreport", received);
            device.sendReport(0, report).catch(() => finish(false));
        });
    }

    const titles = {
        unlock: "Unlock MiniMi++",
        arm: "Open the upload window",
        trial: "Start the trial firmware",
        confirm: "Keep the trial firmware"
    };
    let phase = "idle";
    let transferring = false;
    let clock;
    let deadline;
    const uploadPhase = () => ["upload", "upload_step", "upload_select"].includes(phase);

    let currentDecision;
    function closeDecision(token) {
        if (!currentDecision || (token !== undefined && token !== currentDecision.token)) return;
        clearInterval(currentDecision.timer);
        currentDecision.dialog.close();
        currentDecision = null;
    }

    function decision({token, step, title, description, detail, action, warning, seconds, version, windowId}, done) {
        closeDecision();
        const dialog = document.getElementById("dfu_decision");
        const find = selector => dialog.querySelector(selector);
        const active = currentDecision = {dialog, token};
        dialog.dataset.step = step;
        const steps = find(".dfu-steps");
        steps.setAttribute("aria-label", "Step " + step + " of 4");
        steps.style.setProperty("--step-position", (step - 1) * 100 + "%");
        Array.from(steps.children).forEach((item, i) => {
            if (i === step - 1) item.setAttribute("aria-current", "step");
            else item.removeAttribute("aria-current");
        });
        find("h3").textContent = title;
        const uploaded = uploadedVersions(windowId);
        // Before restart the keyboard reports the source. After restart it reports the trial.
        if (step === 3) showVersions(dialog, version, uploaded.selected);
        else if (step === 4) showVersions(dialog, uploaded.installed, version);
        else showVersions(dialog);
        find(".description").textContent = description;
        find(".detail").textContent = detail;
        const input = find("input"), proceed = find(".primary");
        find("strong").hidden = input.hidden = !warning;
        find("strong").textContent = warning;
        input.value = "";
        proceed.textContent = action;
        proceed.disabled = !!warning;
        input.oninput = () => { proceed.disabled = input.value !== warning; };
        const finish = accepted => {
            if (currentDecision !== active || (accepted && warning && input.value !== warning)) return;
            closeDecision(token);
            done(accepted);
        };
        const cancel = find(".close");
        cancel.textContent = "Cancel";
        cancel.onclick = () => finish(false);
        dialog.oncancel = event => { event.preventDefault(); finish(false); };
        proceed.onclick = () => finish(true);
        find("progress").hidden = !seconds;
        dialog.showModal();
        (warning ? input : cancel).focus();
        if (seconds) {
            // A new deadline for each visible decision, independent of Vial polling.
            const bar = find("progress");
            bar.max = seconds;
            const button = step === 3 ? proceed : cancel;
            const counter = document.createElement("span");
            counter.textContent = seconds + " s";
            button.append(" ", counter);
            // Keep the first digit aligned when the countdown drops below ten.
            counter.style.width = counter.getBoundingClientRect().width + "px";
            const end = performance.now() + seconds * 1000;
            const tick = () => {
                if (currentDecision !== active) return;
                const remaining = Math.max(0, (end - performance.now()) / 1000);
                const text = Math.ceil(remaining) + " s";
                if (counter.textContent !== text) counter.textContent = text;
                bar.value = remaining;
                if (!remaining) finish(step === 3);
            };
            active.timer = setInterval(tick, 100);
            tick();
        }
    }

    function unlockProgress(remaining) {
        if (phase !== "unlock") return false;
        if (remaining === null) {
            prompt({stage: "idle"});
            return true;
        }
        // The MiniMi++ challenge counts down in 200 ms polls and resets on release.
        const dialog = document.getElementById("dfu_hold");
        dialog.querySelector("time").textContent = (remaining / 5).toFixed(1) + " s";
        const progress = dialog.querySelector("progress");
        progress.value = progress.max - remaining;
        return true;
    }

    const uploadClosed = "Upload window closed. Close this dialog and refresh the firmware status.";

    function setUploadStatus(output, message, isError = false) {
        output.classList.toggle("error", isError);
        output.textContent = message;
    }

    function prompt({stage, seconds, left, right}) {
        const hold = document.getElementById("dfu_hold");
        const upload = document.getElementById("ble_dfu");
        const changed = phase !== stage;
        phase = stage;
        clearInterval(clock);
        if (changed) hold.close();
        if (stage === "uploaded") {
            if (upload.open && !transferring) upload.close();
            return;
        }
        if (stage === "idle") {
            upload.querySelector("time").textContent = "";
            if (upload.open && !upload.querySelector("input").disabled) {
                setUploadStatus(upload.querySelector("output"), uploadClosed, true);
                upload.querySelector("input").disabled = true;
                upload.querySelector(".primary").disabled = true;
            }
            return;
        }
        const uploading = uploadPhase();
        const time = (uploading ? upload : hold).querySelector("time");
        const timed = uploading || stage === "arm" || stage === "trial";
        if (timed) {
            // Interpolate the keyboard's deadline between status reports. This
            // is the action window, never an estimate of key-down progress.
            deadline = performance.now() + seconds * 1000;
            if (stage === "upload_select" && (transferring || !seconds)) {
                time.textContent = "";
                return;
            }
            const tick = () => {
                const left = Math.max(0, Math.ceil((deadline - performance.now()) / 1000));
                time.textContent = Math.floor(left / 60) + ":" + String(left % 60).padStart(2, "0");
                time.classList.toggle("urgent", left <= 10);
                if (!left) clearInterval(clock);
            };
            clock = setInterval(tick, 250);
            tick();
        } else {
            time.textContent = "";
            time.classList.remove("urgent");
        }
        if (!changed || uploading) return;
        if (stage === "trial" && upload.open) upload.close();
        const unlock = stage === "unlock";
        const keys = hold.querySelectorAll("kbd");
        keys[0].textContent = left;
        keys[1].textContent = right;
        keys[2].hidden = hold.querySelector("span").hidden = unlock;
        hold.querySelector("h3").textContent = titles[stage];
        hold.querySelector("#hold_help").innerHTML = unlock
            ? "Hold both keys until the bar fills, then release."
            : "Hold both modifiers, then press D.<br><strong>Hold all three for 5 seconds, then release.</strong>";
        hold.querySelector("progress").hidden = !unlock;
        hold.querySelector("small").textContent = unlock
            ? "Unlock only on a trusted computer. Use Security → Lock when finished."
            : stage === "confirm" ? "Hiding these instructions does not confirm the update. Restarting before confirmation requests a rollback."
            : "Time left to complete the hold and release the keys.";
        const hide = hold.querySelector("button");
        hide.disabled = false;
        hide.textContent = unlock ? "Close" : stage === "confirm" ? "Hide instructions" : "Hide";
        hide.onclick = () => {
            if (!unlock) return hold.close();
            hide.disabled = true;
            hide.textContent = "Cancelling…";
            _vialglue_cancel_unlock();
        };
        hold.oncancel = event => { if (unlock) event.preventDefault(); };
        if (unlock) unlockProgress(50);
        hold.showModal();
    }

    function show(windowId, installed, usb, send, notify) {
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
        const showSelection = (version = "pending") => showVersions(dialog, installed, version);
        showSelection();
        const progress = dialog.querySelector("progress");
        dialog.querySelector(".dfu-steps").hidden = phase === "upload";
        dialog.querySelector("h3").textContent = "Upload firmware via " + (usb ? "USB" : "Bluetooth");
        start.textContent = usb ? "Upload via USB" : "Choose keyboard and upload";
        let controller, submitted = false;
        function dismiss() {
            if (controller) return controller.abort();
            dialog.close();
            if (!submitted) notify("cancelled");
        }
        close.onclick = dismiss;
        dialog.oncancel = event => {
            event.preventDefault();
            dismiss();
        };
        close.textContent = "Close";
        file.value = "";
        showFileName();
        file.disabled = false;
        start.disabled = true;
        let image, selectedVersion;
        const zone = dialog.querySelector("label");
        const clearDrag = () => zone.classList.remove("dragging");
        dialog.ondragover = event => {
            event.preventDefault();
            const allowed = !file.disabled && event.dataTransfer.types.includes("Files");
            event.dataTransfer.dropEffect = allowed ? "copy" : "none";
            zone.classList.toggle("dragging", allowed);
        };
        dialog.ondragleave = event => {
            if (!dialog.contains(event.relatedTarget)) clearDrag();
        };
        dialog.onclose = clearDrag;
        dialog.ondrop = event => {
            event.preventDefault();
            clearDrag();
            if (file.disabled) return;
            file.files = event.dataTransfer.files;
            file.dispatchEvent(new Event("change"));
        };
        file.onchange = async () => {
            const selected = file.files[0];
            image = undefined;
            showSelection();
            start.disabled = true;
            progress.value = 0;
            if (file.files.length !== 1 || !/\.bin$/i.test(selected.name)) {
                file.value = "";
                showFileName();
                setUploadStatus(status, "Choose one signed .bin file.", true);
                return;
            }
            showFileName(selected.name);
            setUploadStatus(status, "Checking firmware image…");
            try {
                const bytes = await readImage(selected);
                if (!dialog.open || file.disabled || file.files[0] !== selected) return;
                selectedVersion = checkVersion(bytes, installed, showSelection);
                image = bytes;
                setUploadStatus(status, usb ? "Ready to upload. Keep the USB cable connected."
                    : "Choose the same MiniMi++ in the Bluetooth picker.");
                start.disabled = false;
            } catch (error) {
                if (dialog.open && !file.disabled && file.files[0] === selected) {
                    setUploadStatus(status, error.message, true);
                }
            }
        };
        progress.value = 0;
        setUploadStatus(status, "Choose a newer signed .bin file. " + (usb
            ? "Then click Upload via USB." : "Then select this MiniMi++ in the Bluetooth picker."));
        start.onclick = async () => {
            if (!image || controller) return;
            if (!uploadPhase() || performance.now() >= deadline) {
                setUploadStatus(status, uploadClosed, true);
                return;
            }
            // A cancelled Bluetooth chooser can be retried in the same window.
            if (!submitted) {
                submitted = true;
                notify("started");
            }
            transferring = true;
            const separateDeadlines = phase === "upload_select";
            if (separateDeadlines) {
                clearInterval(clock);
                dialog.querySelector("time").textContent = "";
            }
            let stage = "picker";
            file.disabled = start.disabled = true;
            close.textContent = "Stop";
            controller = new AbortController();
            try {
                const update = fraction => {
                    progress.value = fraction;
                    setUploadStatus(status, "Uploading " + Math.floor(fraction * 100) + (usb
                        ? "% · Keep the USB cable connected." : "% · Stay connected and maintain sufficient charge."));
                };
                const beginTransfer = () => {
                    stage = "transfer";
                    setUploadStatus(status, "Preparing the keyboard’s update slot…");
                };
                const started = separateDeadlines ? beginUpload(send, windowId) : Promise.resolve();
                if (usb) {
                    await started;
                    controller.signal.throwIfAborted();
                    beginTransfer();
                    await uploadUsb(send, windowId, image, update, controller.signal);
                } else {
                    // requestDevice needs a direct user gesture on the browser main thread.
                    const [device] = await Promise.all([navigator.bluetooth.requestDevice({
                        // A paired HID entry alone may have no usable GATT connection.
                        // Only list MiniMi++ devices advertising the SMP service.
                        filters: [{namePrefix: "MiniMi++", services: [SERVICE]}]
                    }), started]);
                    controller.signal.throwIfAborted();
                    stage = "connect";
                    setUploadStatus(status, "Connecting to the Bluetooth GATT service…");
                    const server = await device.gatt.connect();
                    controller.signal.throwIfAborted();
                    stage = "discovery";
                    setUploadStatus(status, "Checking the BLE update service and upload window…");
                    await upload(server, windowId, image, update, controller.signal, beginTransfer);
                }
                setUploadStatus(status, phase === "upload" ? "Upload complete. Follow the instructions in Firmware Upgrade."
                    : "Upload complete. Keep this tab open for the restart prompt.");
                if (phase !== "upload" && !controller.signal.aborted) {
                    try {
                        sessionStorage.setItem(versionsKey, JSON.stringify({windowId, installed, selected: selectedVersion}));
                    } catch { /* A missing display label must not interrupt DFU. */ }
                    notify("completed");
                }
                if (phase === "uploaded") dialog.close();
            } catch (error) {
                if (stage === "picker" && error.name === "NotFoundError") {
                    setUploadStatus(status, "No keyboard selected. Retry while the timer is running. If the list stays empty, check that the keyboard is advertising the DFU service.", true);
                } else if (stage === "connect") {
                    setUploadStatus(status, "Bluetooth GATT connection failed. No image sent. " + error.message, true);
                } else {
                    setUploadStatus(status, error.message || "Transfer stopped. Check the keyboard before retrying.", true);
                }
                if (stage !== "transfer" && uploadPhase() && performance.now() < deadline) {
                    file.disabled = start.disabled = false;
                }
            } finally {
                // Leave the OS-owned HID connection intact.
                transferring = false;
                controller = null;
                close.textContent = "Close";
            }
        };
        dialog.showModal();
    }

    return {prompt, unlockProgress, decision, closeDecision, show, upload, uploadUsb, readImage, checkVersion, checkReply, responseTimeout, reconnectMs,
            attachTrialReceipt, clearTrialReceipt, rememberRestart, takeRestart, matchesTrial, showReconnectVersions};
})();

if (typeof module !== "undefined") module.exports = MiniMiDfu;
