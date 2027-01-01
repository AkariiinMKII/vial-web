// Run with Node 22+. Exercise the page against a shared, fail-fast lock manager.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const {isAktReport} = require("../src/ble-dfu.js");
const html = fs.readFileSync(require.resolve("../src/index.html"), "utf8");
assert(!html.split('id="startup_inner"')[1].split('id="startup_btn"')[0].includes("dfu-versions"));
assert(html.includes('<h3>Reconnecting…</h3>'));
assert(html.includes('<h3 id="rollback_title">Rolling back…</h3>'));
assert(html.includes('<h3 id="ble_dfu_title">Upload</h3>'));
const script = new vm.Script(html.match(/<script>([\s\S]*?)<\/script>/)[1]);
const tick = () => new Promise(resolve => setImmediate(resolve));
const held = new Set();
const locks = {
    async request(name, options, run) {
        assert.equal(options.ifAvailable, true);
        if (held.has(name)) return run(null);
        held.add(name);
        try { return await run({name}); }
        finally { held.delete(name); }
    }
};

function tab(productId = 0x323e, {runWorker = false} = {}) {
    const device = {
        vendorId: 0xa1ca, productId, opens: 0,
        async open() { this.opens++; this.opened = true; },
        async close() { this.opened = false; }
    };
    const hid = new EventTarget();
    hid.requestDevice = async () => [device];
    const elements = {};
    const page = vm.createContext({
        MiniMiDfu: {isAktReport, prompt() {}, closeDecision() {}, reconnectMs: 60000, responseTimeout: ms => ms},
        navigator: {hid, locks}, window: new EventTarget(), HTMLCanvasElement: class {},
        document: {querySelector: () => null,
                   getElementById: id => elements[id] ??= Object.assign(new EventTarget(), {style: {}})},
        location: {reload() { page.reloaded = true; }},
        clearInterval, clearTimeout
    });
    page.HTMLCanvasElement.prototype.transferControlToOffscreen = () => {};
    script.runInContext(page);
    if (!runWorker) page.startWorker = () => {};
    page.device = device;
    page.disconnect = (target = device) =>
        hid.dispatchEvent(Object.assign(new Event("disconnect"), {device: target}));
    page.message = cmd => page.my_onmessage({data: {cmd}});
    page.get = page.document.getElementById;
    return page;
}

async function restorePicker() {
    assert(html.includes('<h3 id="restore_file_title">File</h3>'));
    const page = tab();
    const report = "Vial restore report\nKeymap: Applied\nCheck Security → Lock\n# & %";
    const link = {clicks: 0, click() { this.clicks++; }};
    page.document.createElement = tag => { assert.equal(tag, "a"); return link; };
    page.my_onmessage({data: {cmd: "save_restore_report", report}});
    assert.equal(link.download, "vial-restore-report.txt");
    assert.equal(link.clicks, 1);
    assert.equal(link.href, "data:text/plain;charset=utf-8," + encodeURIComponent(report));
    assert.equal(page.device.opens, 0);
    const dialog = page.get("restore_file");
    const sent = [];
    page.PThread = {runningWorkers: [{postMessage: event => sent.push(event.payload)}]};
    const fields = {};
    const field = dialog.querySelector = name => fields[name] ??= {};
    dialog.showModal = () => { dialog.open = true; };
    dialog.close = () => { dialog.open = false; };
    const label = field("label"), next = field(".primary"), input = field("input");
    label.classList = {toggle() {}, remove() {}};
    label.contains = target => target === input;
    const send = (mode, sequence, state, token = 7) => page.my_onmessage({
        data: {cmd: "load_layout", restore: {mode, sequence, token, state, message: state, button: "Next"}}
    });
    Object.defineProperty(input, "value", {set(value) {
        if (value === "" && this.files) this.files.length = 0;
    }});
    const choose = async (...files) => { input.files = files; await input.onchange(); };
    const file = new File(["{}"], "sample.vil");
    send("open");
    assert(dialog.open && next.disabled);
    const drop = {target: next, dataTransfer: {files: [file]}, preventDefault() { this.prevented = true; }};
    dialog.ondrop(drop);
    assert(drop.prevented && !sent.length);
    drop.target = input;
    dialog.ondrop(drop);
    await tick();
    assert(sent.pop().includes('7, 1, "check", "7b7d"'));
    send("result", 1, "ready", 8);
    assert(next.disabled);
    send("result", 1, "ready");
    assert(!next.disabled && field(".file-name").textContent === "sample.vil");
    await choose(new File([], "bad.bin"));
    assert.equal(field("output").textContent, "Vial backups must be .vil files.");
    assert(next.disabled && !sent.length);
    await choose(file, file);
    assert.equal(field("output").textContent, "Vial can check only one backup at a time.");
    assert(next.disabled && !sent.length);
    let settle;
    const slow = choose({name:"slow.vil", arrayBuffer: () => new Promise(done => { settle = done; })});
    await choose(file);
    settle(new Uint8Array([42]));
    await slow;
    assert.equal(sent.length, 1);
    assert(sent.pop().includes('7, 5, "check", "7b7d"'));
    send("result", 1, "ready");
    assert(next.disabled);
    send("result", 5, "error");
    assert(next.disabled && !input.disabled && field("output").className === "error");
    await choose(file);
    send("result", 6, "partial");
    next.onclick();
    next.onclick();
    assert(sent.pop().includes('7, 6, "next"') && sent.length === 1);
    send("close");
    assert(!dialog.open);
    send("open");
    dialog.oncancel({preventDefault() {}});
    assert(!dialog.open && sent.pop().includes('7, 0, "cancel"'));
    send("open");
    await choose(new File([new Uint8Array(1024 * 1024 + 1)], "large.vil"));
    assert.equal(field("output").textContent, "The backup exceeds the 1 MB limit.");
    await choose({name: "private.vil", async arrayBuffer() { throw new Error("private path"); }});
    assert.equal(field("output").textContent, "Vial could not open this backup file.");
    assert(next.disabled && !input.disabled && !field(".cancel").disabled);
    dialog.oncancel({preventDefault() {}});
    const cancel = field(".cancel");
    send("open");
    const late = choose({name: "late.vil", arrayBuffer: () => new Promise(done => { settle = done; })});
    const before = sent.length;
    send("unavailable", 0, "The selected keyboard changed.");
    settle(new Uint8Array([42]));
    await late;
    send("result", 1, "ready");
    next.onclick();
    assert(sent.length === before && input.disabled && next.hidden && label.hidden);
    assert.equal(field("output").textContent, "The selected keyboard changed.");
    assert(cancel.textContent === "Close" && !cancel.disabled);
    cancel.onclick({preventDefault() {}});
    assert(!dialog.open && sent.pop().includes('7, 1, "cancel"'));

    const session = page.connect();
    await tick();
    send("open", 0, null, 8);
    assert(!next.hidden && !label.hidden && cancel.textContent === "Cancel");
    await choose(file);
    assert(next.disabled && cancel.disabled);
    page.disconnect();
    await session;
    send("result", 1, "ready", 8);
    assert(dialog.open && next.hidden && label.hidden && input.disabled);
    assert.equal(field("output").textContent, "The keyboard disconnected.");
    assert(!cancel.disabled && cancel.textContent === "Close");
    dialog.oncancel({preventDefault() {}});
    assert(!dialog.open && !held.size);
    console.log("Backup picker, drop bounds, retries, stale validation and Cancel PASS");
}

async function backupPicker() {
    const page = tab(), sent = [], writes = [];
    page.PThread = {runningWorkers: [{postMessage: msg => sent.push(msg.payload)}]};
    const layout = '{"profile":"test"}';
    const save = async token => {
        page.my_onmessage({data: {cmd: "save_layout", token, layout}});
        await tick();
    };
    page.window.showSaveFilePicker = async () => { throw {name: "AbortError"}; };
    await save(1);
    assert(sent.pop().endsWith('save_event(webmain.window, 1, "cancel")'));
    const handle = {name: "other.txt", async createWritable() {
        return {async write(text) { writes.push(text); }, async close() { writes.push("closed"); }};
    }};
    page.window.showSaveFilePicker = async () => handle;
    await save(2);
    assert(sent.pop().endsWith('save_event(webmain.window, 2, "extension")') && !writes.length);
    handle.name = "layout.VIL";
    await save(3);
    assert.deepEqual(writes, [layout, "closed"]);
    assert(sent.pop().endsWith('save_event(webmain.window, 3, "saved")'));
    handle.createWritable = async () => ({async write() { throw new Error("private path"); }});
    await save(4);
    assert(sent.pop().endsWith('save_event(webmain.window, 4, "error")'));
    handle.createWritable = async () => ({async write() {}, async close() { throw new Error("private path"); }});
    await save(5);
    assert(sent.pop().endsWith('save_event(webmain.window, 5, "error")'));
    delete page.window.showSaveFilePicker;
    const link = {setAttribute(key, value) { this[key] = value; }, click() { this.clicked = true; }};
    page.document.createElement = () => link;
    await save(6);
    assert(link.clicked && link.download === "layout.vil" && link.href.endsWith(encodeURIComponent(layout)));
    assert(sent.pop().endsWith('save_event(webmain.window, 6, "download")'));
    link.clicked = false;
    await save(0);
    assert(link.clicked && !sent.length && !page.device.opens);
    console.log("AKT save picker, invalid extension, write failure, fallback and native bypass PASS");
}

async function test() {
    await backupPicker();
    await restorePicker();
    const first = tab(), second = tab(), other = tab(1);
    const session = first.connect();
    await tick();
    assert(first.device.opened);

    // A late firmware poll must not finish the retry or a different request.
    const report = (op, seq, status = 0) => {
        const bytes = new Uint8Array(32);
        bytes.set([0x08, 0x41, 0x4b, 0x54, 1, op, seq, status]);
        return new DataView(bytes.buffer);
    };
    let wait;
    first.setTimeout = (_, delay) => { wait = delay; return 1; };
    first._vialglue_set_response_error = () => {};
    first.device.sendReport = async () => {};
    const send = (op, seq) => first.my_onmessage({
        data: {cmd: "write_device", data: new Uint8Array(report(op, seq, 255).buffer)}
    });
    send(7, 255);
    assert.equal(wait, 1500);
    first.read_timeout();
    assert(!first.acceptHidReport(report(7, 255)));
    send(7, 0);
    assert(!first.acceptHidReport(report(7, 255)));
    assert(!first.acceptHidReport(report(7, 0, 255)));
    assert(!first.acceptHidReport(report(8, 0)));
    assert(first.acceptHidReport(report(7, 0)));
    first.read_timeout();
    first.MiniMiDfu.responseTimeout = () => 30000;
    send(7, 42);
    assert.equal(wait, 30000);
    first.read_timeout();
    for (const op of [11, 12, 14, 15, 16, 17, 18]) {
        let attached = false;
        first.MiniMiDfu.attachTrialReceipt = data => { attached = true; assert.equal(data[5], op); };
        send(op, 2);
        assert.equal(attached, [11, 12, 14].includes(op));
        assert.equal(wait, 1500);
        assert(!first.acceptHidReport(report(7, 2)));
        assert(!first.acceptHidReport(report(op, 1)));
        assert(first.acceptHidReport(report(op, 2)));
        first.read_timeout();
        assert(!first.acceptHidReport(report(op, 2)));
    }
    send(4, 1);
    assert.equal(wait, 500);
    assert(!first.acceptHidReport(report(7, 0)));
    assert(first.acceptHidReport(report(4, 1)));
    first.read_timeout();
    assert(other.acceptHidReport(report(7, 0)));
    // A VIA lighting response must reach the editor even with a DFU-like byte at offset 5.
    const brightness = new DataView(new ArrayBuffer(32));
    brightness.setUint8(0, 8);
    brightness.setUint8(1, 0x80);
    brightness.setUint8(5, 10);
    assert(first.acceptHidReport(brightness));

    first.MiniMiDfu.responseTimeout = ms => ms;
    // WebHID must not let the uploader and Qt poll overwrite each other.
    const sent = [];
    first.device.sendReport = async (_, bytes) => { sent.push(bytes[5]); };
    send(7, 1);
    const fragment = first.dfuHidReport(new Uint8Array(report(10, 3, 255).buffer));
    assert.deepEqual(sent, [7]);
    first.read_timeout();
    assert.deepEqual(sent, [7, 10]);
    send(7, 2);
    assert(!first.acceptHidReport(report(10, 2)));
    assert.deepEqual(sent, [7, 10]);
    assert(!first.acceptHidReport(report(10, 3, 5)));
    assert.equal((await fragment)[7], 5);
    assert.deepEqual(sent, [7, 10, 7]);
    assert(!first.acceptHidReport(report(10, 3)));
    assert(first.acceptHidReport(report(7, 2)));
    first.read_timeout();
    const started = first.dfuHidReport(new Uint8Array(report(13, 12, 255).buffer));
    assert(!first.acceptHidReport(report(10, 12)));
    assert(!first.acceptHidReport(report(13, 12, 255)));
    assert(!first.acceptHidReport(report(13, 12)));
    assert.equal((await started)[5], 13);
    const lost = assert.rejects(first.dfuHidReport(new Uint8Array(report(10, 4, 255).buffer)), /connection lost/);

    first.disconnect(other.device);
    const unrelated = other.connect();
    await second.connect();
    assert.equal(second.device.opens, 0);
    assert.match(second.get("connection_error").textContent, /another tab/);
    assert.equal(second.get("startup_btn").disabled, false);
    assert(other.device.opened);
    other.message("close_device");
    await unrelated;
    assert(other.reloaded);

    // A Bluetooth upload can outlive the HID link.
    const dialog = first.get("ble_dfu");
    dialog.open = true;
    first.disconnect();
    await lost;
    await tick();
    assert(!first.device.opened);
    await second.connect();
    assert.equal(second.device.opens, 0);
    dialog.dispatchEvent(new Event("close"));
    await session;
    assert.equal(held.size, 0);

    const retry = second.connect();
    await tick();
    assert(second.device.opened && second.get("connection_error").hidden);
    const routeNotice = "Vial is pinned to another connection.";
    second.my_onmessage({data: {cmd: "fatal_error", msg: routeNotice}});
    await retry;
    assert.equal(second.get("connection_error").textContent, routeNotice);
    assert(!second.device.opened);
    assert.equal(held.size, 0);
    const failed = tab();
    failed.device.open = async () => { throw Error("unplugged"); };
    await failed.connect();
    assert.equal(held.size, 0);
    assert.equal(failed.get("startup_btn").disabled, false);

    // The initial VID/PID reservation must not outlive a standard Vial reply.
    const sharedIds = tab(), verified = tab();
    const ordinary = sharedIds.connect();
    await tick();
    assert.equal(held.size, 1);
    sharedIds.message("standard_device");
    await tick();
    assert(sharedIds.device.opened && !held.size);
    const active = verified.connect();
    await tick();
    assert(verified.device.opened && held.size === 1);
    sharedIds.message("close_device");
    await ordinary;
    assert.equal(held.size, 1);
    verified.disconnect();
    await active;
    assert.equal(held.size, 0);

    // Reconnect only a single, already granted Vial collection after a trial.
    const resumed = tab(0xa546);
    resumed.Date = Date;
    resumed.device.collections = [{usagePage: 0xff60, usage: 0x61}];
    resumed.navigator.hid.requestDevice = () => { throw Error("must not request access"); };
    resumed.navigator.hid.getDevices = async () => [resumed.device];
    resumed.MiniMiDfu.matchesTrial = async (d, id) => d === resumed.device && id === "trial";
    const resume = id => resumed.reconnectTrial({id, vendorId: resumed.device.vendorId, productId: resumed.device.productId, started: Date.now() - 4000});
    await resume("wrong");
    assert.equal(resumed.device.opened, false);
    assert.match(resumed.get("connection_error").textContent, /verify/);
    const resumedSession = resume("trial");
    await tick();
    assert(resumed.device.opened && held.size === 1);
    resumed.disconnect();
    await resumedSession;
    resumed.navigator.hid.getDevices = async () => [resumed.device, resumed.device];
    const opens = resumed.device.opens;
    await resume("trial");
    assert.equal(resumed.device.opens, opens);
    assert.match(resumed.get("connection_error").textContent, /manually/);

    // A slow enumeration must not open the device after the reconnect deadline.
    const late = tab();
    late.device.collections = resumed.device.collections;
    late.Date = {now: () => 4000};
    late.navigator.hid.getDevices = async () => {
        assert.equal(late.get("startup").className, "reconnecting");
        late.Date.now = () => late.MiniMiDfu.reconnectMs;
        return [late.device];
    };
    await late.reconnectTrial({id: "trial", vendorId: 0xa1ca, productId: 0x323e, started: 0});
    assert.equal(late.device.opens, 0);
    assert.equal(late.get("startup").className, "");
    assert.equal(late.get("startup_btn").value, "Start Vial");

    const missing = tab();
    let elapsed = 0, attempts = 0;
    missing.Date = {now: () => elapsed};
    missing.setTimeout = (fn, ms) => { elapsed += ms; fn(); };
    missing.navigator.hid.getDevices = async () => { attempts++; return []; };
    await missing.reconnectTrial({id: "trial", vendorId: 0xa1ca, productId: 0x323e, started: 0});
    assert.equal(elapsed, 60000);
    assert.equal(attempts, 57);
    assert.equal(missing.get("startup_btn").value, "Start Vial");
    assert.match(missing.get("connection_error").textContent, /manually/);
    assert.equal(missing.get("startup").className, "");
    assert.equal(missing.get("startup_btn").disabled, false);
    const manual = missing.get("startup_btn").onclick();
    await tick();
    assert(missing.device.opened);
    missing.disconnect();
    await manual;

    // Only an accepted rollback ends HID and starts the ten-second countdown.
    const rollback = tab(0x323e, {runWorker: true});
    const timers = new Map();
    const noop = () => {};
    let now = 0;
    Object.assign(rollback, {
        performance: {now: () => now},
        setTimeout(fn, ms) { timers.set(ms, fn); return ms; },
        clearTimeout(ms) { timers.delete(ms); },
        setInterval: noop, PThread: {runningWorkers: [{postMessage: noop}]},
        allocateUTF8: noop, _vialglue_set_device_desc: noop,
        _malloc: () => 0, _free: noop, setValue: noop, _vialglue_set_response: noop
    });
    let cleared = 0;
    rollback.MiniMiDfu.attachTrialReceipt = noop;
    rollback.MiniMiDfu.clearTrialReceipt = () => cleared++;
    rollback.device.sendReport = async () => {};
    const notice = rollback.get("dfu_rollback");
    notice.showModal = () => { notice.open = true; };
    const rollingBack = rollback.connect();
    await tick();
    const requestRollback = seq => rollback.my_onmessage({
        data: {cmd: "write_device", data: new Uint8Array(report(14, seq, 255).buffer)}
    });
    requestRollback(1);
    rollback.device.oninputreport({data: report(14, 1, 1)});
    assert(!notice.open && !timers.size && !cleared && rollback.device.opened);
    requestRollback(2);
    rollback.device.oninputreport({data: report(14, 1)});
    assert(!notice.open && !cleared);
    rollback.device.oninputreport({data: report(14, 2)});
    rollback.disconnect();
    rollback.message("close_device");
    await rollingBack;
    assert.equal(cleared, 1);
    assert(!held.size && !rollback.device.opened && notice.open && !rollback.reloaded);
    const countdown = rollback.get("rollback_countdown");
    function advanceTo(time) {
        assert.equal(timers.size, 1);
        const [timer] = timers.values();
        timers.clear();
        now = time;
        timer();
    }
    assert.equal(countdown.textContent, "Returning to the start page in 10 seconds.");
    assert(timers.has(1000));
    advanceTo(3250); // A delayed callback should skip the missed ticks.
    assert.equal(countdown.textContent, "Returning to the start page in 7 seconds.");
    assert(timers.has(750));
    advanceTo(9000);
    assert.equal(countdown.textContent, "Returning to the start page in 1 second.");
    assert(!rollback.reloaded);
    advanceTo(10000);
    assert(rollback.reloaded && !timers.size);

    const leaving = tab();
    const open = leaving.connect();
    await tick();
    const exitReport = Uint8Array.of(8,65,75,84,1,18,0,255,2,255);
    const arm = data => leaving.my_onmessage({data: {cmd: "exit_release", data}});
    const hide = (persisted = false) =>
        leaving.window.dispatchEvent(Object.assign(new Event("pagehide"), {persisted}));
    let exitWrites = 0;
    leaving.device.sendReport = async (id, data) => {
        exitWrites++;
        assert.equal(id, 0);
        assert.equal(data, exitReport);
        throw Error("HID closed before delivery");
    };
    hide();
    arm(exitReport);
    leaving.window.dispatchEvent(new Event("blur"));
    hide(true);
    leaving.document.querySelector = () => ({open:true});
    hide();
    leaving.document.querySelector = () => null;
    for (const field of ["dfuTransfer", "queuedWrite", "g_read_timeout", "restarting"]) {
        vm.runInContext(field+" = true", leaving);
        hide();
        vm.runInContext(field+" = "+(field==="restarting"?"false":"null"), leaving);
    }
    arm(null);
    hide();
    assert.equal(exitWrites, 0);
    arm(exitReport);
    hide();
    hide();
    assert.equal(exitWrites, 1);
    leaving.disconnect();
    await open;
    hide();
    assert.equal(exitWrites, 1);
    console.log("Exit release, background tabs, suspended pages, busy HID and failed delivery PASS");

    const fallback = tab();
    delete fallback.navigator.locks;
    const direct = fallback.connect();
    await tick();
    assert(fallback.device.opened && !held.size);
    fallback.disconnect();
    await direct;
    console.log("Tab contention, DFU, retry, failed open, unrelated device and fallback PASS");
}
const timeout = setTimeout(() => { throw Error("Stuck session"); }, 3000);
test().finally(() => clearTimeout(timeout));
