// Run with Node 22+. Exercise the page against a shared, fail-fast lock manager.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const html = fs.readFileSync(require.resolve("../src/index.html"), "utf8");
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

function tab(productId = 0x323e) {
    const device = {
        vendorId: 0xa1ca, productId, opens: 0,
        async open() { this.opens++; this.opened = true; },
        async close() { this.opened = false; }
    };
    const hid = new EventTarget();
    hid.requestDevice = async () => [device];
    const elements = {};
    const page = vm.createContext({
        navigator: {hid, locks}, window: {}, HTMLCanvasElement: class {},
        document: {getElementById: id => elements[id] ??= Object.assign(new EventTarget(), {style: {}})},
        location: {reload() { page.reloaded = true; }},
        clearInterval, clearTimeout
    });
    page.HTMLCanvasElement.prototype.transferControlToOffscreen = () => {};
    script.runInContext(page);
    page.startWorker = () => {};
    page.device = device;
    page.disconnect = (target = device) =>
        hid.dispatchEvent(Object.assign(new Event("disconnect"), {device: target}));
    page.message = cmd => page.my_onmessage({data: {cmd}});
    page.get = page.document.getElementById;
    return page;
}

async function test() {
    const first = tab(), second = tab(), other = tab(1);
    const session = first.connect();
    await tick();
    assert(first.device.opened);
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
    second.message("fatal_error");
    await retry;
    assert.equal(held.size, 0);
    const failed = tab();
    failed.device.open = async () => { throw Error("unplugged"); };
    await failed.connect();
    assert.equal(held.size, 0);
    assert.equal(failed.get("startup_btn").disabled, false);

    // The initial VID/PID reservation must not outlive a nonmatching UID.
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
