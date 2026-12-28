// SPDX-License-Identifier: GPL-2.0-or-later
// MiniMi++ only. WebHID authorizes the window, Web Bluetooth carries SMP.
const MiniMiDfu = (() => {
    const SERVICE = "8d53dc1d-1db7-4cd3-868b-8a527460aa84";
    const SMP = "da2e7828-fbce-4e01-ae9e-261174997c48";
    const WINDOW = "64ea228d-44e9-403e-a4c1-971075141c3e";
    const MAX_SIZE = 0x5f000;
    const CHUNK = 128;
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

    // SMP v1, image upload only. One definite-length CBOR map per ATT write.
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
            const timer = setTimeout(() => finish(new Error("Keyboard response timed out.")), 10000);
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

    async function upload(server, windowId, bytes, progress, signal) {
        const service = await server.getPrimaryService(SERVICE);
        const id = await (await service.getCharacteristic(WINDOW)).readValue();
        let hex = "";
        for (let i = 0; i < id.byteLength; i++) hex += id.getUint8(i).toString(16).padStart(2, "0");
        requireValid(hex.length === 16 && hex === windowId, "Wrong keyboard or expired window. No data sent.");
        const smp = await service.getCharacteristic(SMP);
        await smp.startNotifications();
        try {
            for (let offset = 0; offset < bytes.length; offset += CHUNK) {
                signal.throwIfAborted();
                const next = Math.min(offset + CHUNK, bytes.length);
                await exchange(smp, packet(bytes, offset, offset / CHUNK), next, signal);
                progress(next / bytes.length);
            }
        } finally {
            await smp.stopNotifications().catch(() => {});
        }
    }

    function show(windowId) {
        const dialog = document.getElementById("ble_dfu");
        if (dialog.open) return;
        const file = dialog.querySelector("input");
        const start = dialog.querySelector("button");
        const close = dialog.querySelector("button:last-of-type");
        const status = dialog.querySelector("output");
        const progress = dialog.querySelector("progress");
        let controller;
        close.onclick = () => controller ? controller.abort() : dialog.close();
        dialog.oncancel = event => {
            if (controller) {
                event.preventDefault();
                controller.abort();
            }
        };
        file.value = "";
        file.disabled = false;
        start.disabled = true;
        file.onchange = () => { start.disabled = !file.files.length; };
        progress.value = 0;
        status.textContent = "Select the signed image, then choose the same MiniMi++ in the Bluetooth picker.";
        start.onclick = async () => {
            file.disabled = start.disabled = true;
            close.textContent = "Stop";
            controller = new AbortController();
            try {
                // requestDevice needs a direct user gesture on the browser main thread.
                const device = await navigator.bluetooth.requestDevice({
                    filters: [{namePrefix: "MiniMi++"}], optionalServices: [SERVICE]
                });
                controller.signal.throwIfAborted();
                const bytes = await readImage(file.files[0]);
                const server = await device.gatt.connect();
                await upload(server, windowId, bytes, fraction => {
                    progress.value = fraction;
                    status.textContent = "Uploading " + Math.floor(fraction * 100) + "% · Keep USB power connected.";
                }, controller.signal);
                status.textContent = "Transfer complete. Close this dialog and check the trial boot instructions.";
            } catch (error) {
                status.textContent = error.message || "Transfer stopped. Check the keyboard before retrying.";
            } finally {
                // Leave the OS-owned HID connection intact.
                controller = null;
                close.textContent = "Close";
            }
        };
        dialog.showModal();
    }

    return {show, upload, readImage, checkReply};
})();

if (typeof module !== "undefined") module.exports = MiniMiDfu;
