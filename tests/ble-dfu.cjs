// Run with Node 22+ and an optional local signed MiniMi++ image.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const client = require("../src/ble-dfu.js");
const id = "1011121314151617";
const controller = new AbortController();
const file = data => new Blob([data]);

async function decisions() {
    const vm = require("node:vm");
    const fields = new Map(), outcomes = [];
    let focused;
    const field = name => {
        if (!fields.has(name)) fields.set(name, {
            focus() { focused = name; },
            append(space, counter) { this.counter = counter; }
        });
        return fields.get(name);
    };
    const output = field("output");
    output.classList = {toggle(name, enabled) { output[name] = enabled; }};
    field(".dfu-versions").replaceChildren = function (...nodes) {
        this.children = nodes.filter(node => typeof node !== "string");
        this.textContent = nodes.map(node => node.textContent ?? node).join("");
    };
    Object.assign(field(".dfu-steps"), {
        children: [], setAttribute() {}, style: {setProperty() {}}
    });
    const dialog = {querySelector: field, dataset: {}, showModal() {}, close() {}};
    let now = 0, tick;
    const storage = new Map();
    const context = {
        sessionStorage: {getItem: key => storage.get(key), removeItem: key => storage.delete(key)},
        module: {}, TextEncoder, document: {
            getElementById: () => dialog,
            createElement: () => ({style: {}, getBoundingClientRect: () => ({width: 29})})
        },
        performance: {now: () => now}, setInterval: fn => { tick = fn; }, clearInterval() {}
    };
    vm.runInNewContext(fs.readFileSync(require.resolve("../src/ble-dfu.js"), "utf8"), context);
    const {decision, closeDecision} = context.module.exports;
    const show = step => decision({step, token: step, action: step === 3 ? "Restart" : "Keep firmware",
        version: step === 4 ? "0.1.0+35" : "0.1.0+34", windowId: id,
        warning: step === 1 ? "Check this" : "",
        seconds: step === 1 ? 0 : 10}, yes => outcomes.push(yes));
    show(1);
    assert(field(".dfu-versions").hidden);
    assert.equal(focused, "input");
    assert.equal(field("strong").textContent, "Check this");
    assert(field(".primary").disabled);
    field("input").value = field("strong").textContent;
    field("input").oninput();
    assert(!field(".primary").disabled);
    field(".primary").onclick();
    storage.set("minimi.dfu.versions", JSON.stringify({windowId: id, installed: "0.1.0+34", selected: "0.1.0+35"}));
    context.module.exports.showReconnectVersions(dialog, "16-17-18-19-20-21-22-23");
    assert.equal(field(".dfu-versions").textContent, "0.1.0+34 → 0.1.0+35");
    context.module.exports.showReconnectVersions(dialog, "16-17-18-19-20-21-22-24");
    assert(field(".dfu-versions").hidden);
    show(3);
    assert.equal(field(".dfu-versions").textContent, "0.1.0+34 → 0.1.0+35");
    assert.equal(focused, ".close");
    assert.equal(field(".primary").textContent, "Restart");
    assert.equal(field(".primary").counter.textContent, "10 s");
    assert.equal(field(".close").textContent, "Cancel");
    now += 5300;
    tick();
    assert.equal(field("progress").value, 4.7);
    assert.equal(field(".primary").counter.textContent, "5 s");
    assert.equal(field(".primary").counter.style.width, "29px");
    field(".close").onclick();
    now += 5000;
    tick();
    assert.deepEqual(outcomes, [true, false]);
    show(3);
    now += 10000;
    tick();
    show(4);
    assert.deepEqual(field(".dfu-versions").children.map(slot => slot.textContent), ["0.1.0+34", "0.1.0+35"]);
    assert.equal(field(".dfu-versions").textContent, "0.1.0+34 → 0.1.0+35");
    assert.equal(focused, ".close");
    now += 9999;
    tick();
    assert.equal(field(".close").textContent, "Cancel");
    assert.equal(field(".close").counter.textContent, "1 s");
    assert.equal(field(".primary").textContent, "Keep firmware");
    now++;
    tick();
    assert.deepEqual(outcomes, [true, false, true, false]);
    // Confirm must always use the running version, even if the saved target differs.
    storage.set("minimi.dfu.versions", JSON.stringify({windowId: id, installed: "0.1.0+34", selected: "9.9.9+9"}));
    show(4);
    assert.equal(field(".dfu-versions").textContent, "0.1.0+34 → 0.1.0+35");
    storage.set("minimi.dfu.versions", JSON.stringify({windowId: "another", installed: "1.2.3+4", selected: "0.1.0+35"}));
    show(4);
    assert.equal(field(".dfu-versions").textContent, "— → 0.1.0+35");
    context.module.exports.clearTrialReceipt();
    assert.equal(storage.size, 0);
    show(1);
    assert(field(".dfu-versions").hidden);
    assert.equal(field(".dfu-versions").textContent, "");
    show(3);
    closeDecision();
    now += 10000;
    tick();
    assert.equal(outcomes.length, 4);
    for (const usb of [true, false]) {
        const events = [];
        context.module.exports.show(id, "0.1.0+34", usb, null, event => events.push(event));
        assert.equal(field(".file-name").textContent, "or drag & drop here");
        assert.equal(output.error, false);
        const row = field(".dfu-versions");
        assert(!row.hidden);
        assert.deepEqual(row.children.map(slot => slot.textContent), ["0.1.0+34", "pending"]);
        assert.equal(row.textContent, "0.1.0+34 → pending");
        assert(field(".primary").disabled);
        row.textContent = "0.1.0+34 → 0.1.0+35";
        field(".file-name").textContent = "previous.bin";
        field("input").files = [];
        await field("input").onchange();
        assert.equal(output.error, true);
        assert.equal(field(".file-name").textContent, "or drag & drop here");
        assert.equal(row.textContent, "0.1.0+34 → pending");
        assert(field(".primary").disabled);
        assert.deepEqual(events, []);
        if (usb) field(".close").onclick();
        else dialog.oncancel({preventDefault() {}});
        assert.deepEqual(events, ["cancelled"]);
    }
}

async function test() {
    await decisions();
    const store = new Map();
    global.sessionStorage = {
        setItem: (key, val) => store.set(key, val),
        getItem: key => store.get(key) ?? null,
        removeItem: key => store.delete(key)
    };
    const request = (op, win) => {
        const data = new Uint8Array(32);
        data[5] = op;
        data.fill(win, 8, 16);
        client.attachTrialReceipt(data);
        return data.slice(16);
    };
    const zero = new Uint8Array(16);
    const receipt = request(11, 1);
    assert.notDeepEqual(receipt, zero);
    assert.deepEqual(request(12, 2), zero);
    assert.deepEqual(request(12, 1), receipt);
    assert.equal(client.takeRestart(), null);
    client.rememberRestart();
    const saved = client.takeRestart();
    assert.equal(saved.id, "1-1-1-1-1-1-1-1");
    assert.equal(client.takeRestart(), null);
    class Device extends EventTarget {
        schema = 5;
        async sendReport(_, report) {
            assert.equal(report[5], 7);
            report.set([0, this.schema, 2, 0, 0, 5], 7);
            report.fill(1, 24);
            this.dispatchEvent(Object.assign(new Event("inputreport"), {data: new DataView(report.buffer)}));
        }
    }
    assert(await client.matchesTrial(new Device(), saved.id));
    assert(await client.matchesTrial(Object.assign(new Device(), {schema: 4}), saved.id));
    assert(!await client.matchesTrial(Object.assign(new Device(), {schema: 6}), saved.id));
    assert(!await client.matchesTrial(new Device(), "wrong"));
    client.clearTrialReceipt();
    assert.deepEqual(request(12, 1), zero);
    delete global.sessionStorage;
    assert.deepEqual(request(11, 1), zero);
    const bytes = process.argv[2] ? new Uint8Array(fs.readFileSync(process.argv[2])) : new Uint8Array(256123);
    // MCUboot encodes major, minor, revision and build in the image header.
    const header = new Uint8Array(28);
    header.set([0, 1, 0, 0, 17, 0, 0, 0], 20);
    assert.equal(client.checkVersion(header, "0.1.0+16"), "0.1.0+17");
    assert.throws(() => client.checkVersion(header, "0.1.0+17"), /newer/);
    let displayed;
    assert.throws(() => client.checkVersion(header, "0.1.0+18", label => { displayed = label; }), /newer/);
    assert.equal(displayed, "0.1.0+17");
    assert.throws(() => client.checkVersion(header, "0.2.0+1"), /newer/);
    assert.throws(() => client.checkVersion(header, "Not reported"), /installed/);
    header.set([1, 0, 1, 2, 1, 0, 0, 1], 20);
    assert.equal(client.checkVersion(header, "0.9.0+99"), "1.0.513+16777217");
    assert.equal(client.checkVersion(header, "1.0.513+99"), "1.0.513+16777217");

    if (process.argv[2]) {
        assert.deepEqual(await client.readImage(file(bytes)), bytes);
        const corrupt = bytes.slice();
        corrupt[515] ^= 1;
        await assert.rejects(client.readImage(file(corrupt)), /digest mismatch/);
        await assert.rejects(client.readImage(file(bytes.slice(0, -1))));
    }
    await assert.rejects(client.readImage(file(new Uint8Array(1024))));
    await assert.rejects(client.readImage(file(new Uint8Array(0x5f001))));

    let offset = 0, count = 0, notifications = false;
    const smp = new EventTarget();
    smp.startNotifications = async () => { notifications = true; };
    smp.stopNotifications = async () => { notifications = false; };
    smp.writeValueWithoutResponse = async request => {
        assert(notifications);
        const buf = Buffer.from(request);
        assert(buf.length <= 162);
        assert.deepEqual([...buf.subarray(0, 8)], [2, 0, 0, buf.length - 8, 0, 1, count++ % 256, 1]);
        assert.equal(buf[8], offset ? 0xa2 : 0xa3);
        assert.equal(buf.toString("ascii", 9, 13), "coff");
        assert.equal(buf.readUInt32BE(14), offset);
        // Both transports use a longer first reply deadline, even after the
        // eight-bit SMP sequence number wraps back to zero.
        assert.equal(client.responseTimeout(10000), offset === 0 ? 30000 : 10000);
        if (!offset) assert.equal(buf.readUInt32BE(23), bytes.length);
        const pos = offset ? 18 : 27;
        assert.equal(buf.toString("ascii", pos, pos + 5), "ddata");
        const data = buf.subarray(pos + 7);
        assert.equal(data.length, buf[pos + 6]);
        assert.deepEqual([...data], [...bytes.subarray(offset, offset + 128)]);
        offset += data.length;
        const reply = Buffer.from([3, 0, 0, 11, 0, 1, buf[6], 1, 0xbf, 0x63, 111, 102, 102,
                                   0x1a, 0, 0, 0, 0, 0xff]);
        reply.writeUInt32BE(offset, 14);
        smp.value = new DataView(reply.buffer, reply.byteOffset, reply.length);
        smp.dispatchEvent(new Event("characteristicvaluechanged"));
    };
    const service = {getCharacteristic: async uuid => uuid.startsWith("64ea") ?
        {readValue: async () => new DataView(Uint8Array.from(Buffer.from(id, "hex")).buffer)} : smp};
    const server = {getPrimaryService: async () => service};
    let started = false;
    const missing = {getPrimaryService: async () => { throw new DOMException("missing", "NotFoundError"); }};
    await assert.rejects(client.upload(missing, id, bytes, () => {}, controller.signal,
        () => { started = true; }), /service not found.*No image sent/);
    assert(!started);
    const transfer = expected => client.upload(server, expected, bytes, () => {}, controller.signal);
    await assert.rejects(transfer("0000000000000000"), /Wrong keyboard/);
    assert.equal(count, 0);
    await transfer(id);
    assert.equal(offset, bytes.length);
    assert.equal(client.responseTimeout(1500), 1500);
    assert(!notifications);
    // Reassemble USB fragments and run the same SMP checks as the Bluetooth peer.
    const frame = new Uint8Array(162);
    offset = count = 0;
    let used = 0, reports = 0, pending = false, busy = true;
    const usb = async data => {
        assert.deepEqual([...data.subarray(0, 8)], [8, 0, 77, 80, 7, 10, reports++ % 256, 255]);
        assert.equal(Buffer.from(data.subarray(8, 16)).toString("hex"), id);
        const answer = data.slice();
        answer[7] = 0;
        if (data[16] === 255) {
            assert(pending);
            if (busy) {
                busy = false;
                answer[7] = 5;
                return answer;
            }
            pending = false;
            const view = smp.value;
            answer[8] = view.byteLength;
            answer.set(new Uint8Array(view.buffer, view.byteOffset, view.byteLength), 9);
        } else {
            assert(!pending);
            assert.equal(data[16], used);
            frame.set(data.subarray(17, 17 + Math.min(15, frame.length - used)), used);
            used += 15;
            if (used >= 8 + frame[3]) {
                await smp.writeValueWithoutResponse(frame.subarray(0, 8 + frame[3]));
                used = 0;
                pending = true;
                answer[7] = 5;
            }
        }
        return answer;
    };
    notifications = true;
    const sendUsb = send => client.uploadUsb(send, id, bytes, () => {}, controller.signal);
    await sendUsb(usb);
    assert.equal(offset, bytes.length);
    assert(!pending && used === 0);
    notifications = false;
    console.log("USB HID DFU simulated upload PASS", offset, "bytes,", reports, "reports");
    await assert.rejects(sendUsb(async data => { const r = data.slice(); r[7] = 1; return r; }), /rejected/);
    await assert.rejects(sendUsb(async data => { const r = data.slice(); r[6]++; return r; }), /Unexpected/);
    const reply = new DataView(Uint8Array.of(3, 0, 0, 7, 0, 1, 0, 1, 0xa1, 0x63, 111, 102, 102, 24, 128).buffer);
    client.checkReply(reply, 0, 128);
    assert.throws(() => client.checkReply(reply, 0, 256));
    assert.throws(() => client.checkReply(reply, 1, 128));
    reply.setUint8(7, 0);
    assert.throws(() => client.checkReply(reply, 0, 128));
    smp.writeValueWithoutResponse = async () => {};
    const timer = global.setTimeout;
    global.setTimeout = cb => timer(cb, 1);
    try {
        await assert.rejects(transfer(id), /timed out/);
    } finally {
        global.setTimeout = timer;
    }
    assert.equal(client.responseTimeout(1500), 1500);
    controller.abort();
    await assert.rejects(transfer(id), /aborted/);
    assert(!notifications);
    console.log("BLE DFU simulated upload PASS", offset, "bytes,", count, "packets");
}
test().catch(error => { console.error(error); process.exitCode = 1; });
