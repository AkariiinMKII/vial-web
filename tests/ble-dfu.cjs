// Run with Node 22+ and an optional local signed MiniMi++ image.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const client = require("../src/ble-dfu.js");
const id = "1011121314151617";
const controller = new AbortController();
const file = data => new Blob([data]);

async function test() {
    const bytes = process.argv[2] ? new Uint8Array(fs.readFileSync(process.argv[2])) : new Uint8Array(256123);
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
    const transfer = expected => client.upload(server, expected, bytes, () => {}, controller.signal);
    await assert.rejects(transfer("0000000000000000"), /Wrong keyboard/);
    assert.equal(count, 0);
    await transfer(id);
    assert.equal(offset, bytes.length);
    assert(!notifications);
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
    controller.abort();
    await assert.rejects(transfer(id), /aborted/);
    assert(!notifications);
    console.log("BLE DFU simulated upload PASS", offset, "bytes,", count, "packets");
}
test().catch(error => { console.error(error); process.exitCode = 1; });
