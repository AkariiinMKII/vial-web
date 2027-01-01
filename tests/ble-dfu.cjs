// Run with Node 22+ and an optional local signed MiniMi++ image.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const client = require("../src/ble-dfu.js");
const id = "1011121314151617";
const controller = new AbortController();
const file = data => new Blob([data]);

async function decisions(firmware, target) {
    const vm = require("node:vm");
    const fields = new Map(), outcomes = [];
    let focused;
    const field = name => {
        if (!fields.has(name)) fields.set(name, {
            removeAttribute(attribute) { delete this[attribute]; },
            focus() { focused = name; },
            append(space, counter) { this.counter = counter; }
        });
        return fields.get(name);
    };
    const output = field("output");
    const zone = field("label");
    zone.contains = target => [zone, field("input"), field(".file-name")].includes(target);
    zone.classList = {
        toggle(name, active) { zone.highlighted = active; },
        remove() { zone.highlighted = false; }
    };
    const checklist = field(".upload-checklist");
    const slot = {lastElementChild: {}}, upload = {lastElementChild: {}};
    const restart = {lastElementChild: {}};
    checklist.children = [slot, upload, restart];
    field("time").classList = {toggle() {}};
    field(".dfu-versions").replaceChildren = function (...nodes) {
        this.children = nodes.filter(node => typeof node !== "string");
        this.textContent = nodes.map(node => node.textContent ?? node).join("");
    };
    const steps = field(".dfu-steps");
    steps.setAttribute = (name, value) => { steps[name] = value; };
    steps.children = Array.from({length: 4}, () => ({
        setAttribute(name, value) { this[name] = value; },
        removeAttribute(name) { delete this[name]; }
    }));
    const dialog = {
        querySelector: field, dataset: {},
        showModal() { assert(!this.open); this.open = true; },
        close() { this.open = false; }
    };
    let now = 0, tick;
    const storage = new Map();
    const keys = [{}, {}, {}];
    const hold = {...dialog, querySelectorAll: () => keys};
    const context = {
        sessionStorage: {getItem: key => storage.get(key), removeItem: key => storage.delete(key)},
        module: {}, TextEncoder, crypto, AbortController, document: {
            getElementById: id => id === "dfu_hold" ? hold : dialog,
            createElement: () => ({style: {}, getBoundingClientRect: () => ({width: 29})})
        },
        performance: {now: () => now}, setInterval: fn => { tick = fn; }, clearInterval() {}
    };
    vm.runInNewContext(fs.readFileSync(require.resolve("../src/ble-dfu.js"), "utf8"), context);
    const {decision, closeDecision, prompt, unlockProgress} = context.module.exports;
    field("time").classList.remove = () => {};
    for (const [stage, max] of [["unlock", 50], ["dfu_unlock", 5000], ["uf2_unlock", 5000]]) {
        let frame, finish;
        context.setTimeout = fn => { finish = fn; return 1; };
        context.clearTimeout = () => { finish = undefined; };
        context.requestAnimationFrame = callback => { frame = callback; return 1; };
        context.cancelAnimationFrame = () => { frame = undefined; };
        prompt({stage, seconds: stage === "unlock" ? 0 : 5});
        const bar = field("progress");
        const help = field("#hold_help");
        const instructions = "Press and hold both blue keys beside the space bar.";
        assert.equal(help.textContent, instructions);
        assert.equal(bar.max, max);
        assert.equal(bar.value, 0);
        const cue = field("#unlock_action");
        assert(!cue.hidden && cue.textContent === "Press");
        assert(unlockProgress(max, 1));
        assert.equal(cue.textContent, "Keep holding");
        assert.equal(bar.value, 0);
        assert(unlockProgress(max / 2, 1));
        frame(now + 50);
        assert.equal(bar.value, max / 4);
        // Only interpolate to the most recent confirmed sample, even after a long stall.
        frame(now + 4000);
        assert.equal(bar.value, max / 2);
        unlockProgress(1, 1);
        unlockProgress(max, 2);
        assert.equal(cue.textContent, "Release");
        assert.equal(frame, undefined);
        assert.equal(bar.value, 0);
        assert.match(help.textContent, /Release all keys/);
        unlockProgress(max);
        assert.equal(help.textContent, instructions);
        assert.equal(cue.textContent, "Press");
        unlockProgress(1, 1);
        frame(now + 5000);
        assert.equal(bar.value, max - 1);
        unlockProgress(0);
        assert.equal(bar.value, max);
        assert.equal(cue.textContent, "Release");
        assert(unlockProgress(null));
        assert(hold.open && field(".close").disabled);
        finish();
        assert(!hold.open && !unlockProgress(200));
        prompt({stage, seconds: stage === "unlock" ? 0 : 5});
        unlockProgress(1, 1);
        unlockProgress(null);
        assert(!hold.open && !finish && !frame);
        const image = field(".unlock-layout"), keys = field(".unlock-keys");
        assert(!keys.hidden && image.hidden && !image.src);
        prompt({stage: "unlock", seconds: 0, reference: "aW1hZ2U="});
        assert(keys.hidden && !image.hidden && image.src === "data:image/png;base64,aW1hZ2U=");
        assert.equal(help.textContent, "Press and hold the highlighted keys.");
        unlockProgress(50, 2);
        assert.match(help.textContent, /Release all keys/);
        unlockProgress(50);
        assert.equal(help.textContent, "Press and hold the highlighted keys.");
        unlockProgress(null);
        prompt({stage, seconds: stage === "unlock" ? 0 : 5});
        assert(!keys.hidden && image.hidden && !image.src);
        assert.equal(help.textContent, instructions);
        unlockProgress(null);
        delete context.setTimeout;
        delete context.clearTimeout;
        delete context.requestAnimationFrame;
        delete context.cancelAnimationFrame;
    }
    prompt({stage: "idle"});
    const recovery = {recovery: true, token: 41, seconds: 120, title: "Restart into the UF2 bootloader?",
                      description: "Release both keys.", detail: "Check MCUboot.", action: "Restart into UF2"};
    const answers = [];
    function authorize() {
        prompt({stage: "uf2_unlock", seconds: 5});
        unlockProgress(0);
        const originalClose = hold.close;
        hold.close = () => assert.fail("UF2 must stay in the authorization dialog");
        decision(recovery, choice => answers.push(choice));
        hold.close = originalClose;
        assert(hold.open && !dialog.open && !field(".primary").hidden);
        assert.equal(field("#unlock_action").textContent, "Authorized. Revoking in 120 s");
        assert.equal(hold.dataset.authorized, "true");
        assert.equal(field("progress").max, 120);
        assert.equal(field("progress").value, 120);
        assert.equal(field(".primary").textContent, recovery.action);
        assert.equal(field("small").textContent, recovery.detail);
        assert.equal(focused, ".close");
        assert.equal(field(".close").textContent, "Cancel");
    }
    authorize();
    const staleRestart = field(".primary").onclick, oldTick = tick;
    now += 60000;
    tick();
    assert.equal(field("progress").value, 60);
    assert.equal(field("#unlock_action").textContent, "Authorized. Revoking in 60 s");
    closeDecision(40);
    assert(hold.open);
    closeDecision(41); // Worker timeout or device switch.
    assert(!hold.open && field(".primary").hidden);
    authorize();
    staleRestart();
    oldTick();
    assert.equal(field("progress").value, 120);
    assert(hold.open && !answers.length);
    field(".close").onclick();
    authorize();
    hold.oncancel({preventDefault() {}});
    authorize();
    field(".primary").onclick();
    field(".primary").onclick();
    assert.deepEqual(answers, ["cancel", "cancel", "accept"]);
    authorize();
    now += 119999;
    tick();
    assert.equal(field("#unlock_action").textContent, "Authorized. Revoking in 1 s");
    assert(hold.open && field("progress").value > 0);
    now++;
    tick();
    assert(!hold.open && !hold.dataset.authorized && !field("progress").value);
    authorize();
    now += 121000;
    field(".primary").onclick(); // A suspended tab can miss the last tick.
    assert.deepEqual(answers, ["cancel", "cancel", "accept", "cancel", "cancel"]);
    prompt({stage: "uf2_unlock", seconds: 5});
    context._vialglue_cancel_unlock = () => {};
    field(".close").onclick();
    unlockProgress(0);
    decision(recovery, choice => answers.push(choice));
    assert.equal(answers.at(-1), "cancel");
    assert(!hold.open);
    prompt({stage: "dfu_unlock", seconds: 5});
    assert.equal(field("h3").textContent, "Unlock");
    assert(field(".primary").hidden && field(".close").textContent === "Close");
    assert.equal(field("progress").ariaLabel, "Unlock progress");
    assert.equal(field("progress").max, 5000);
    assert.equal(field("progress").value, 0);
    unlockProgress(null);
    const show = (step, rollback = true, seconds = step === 1 ? 0 : 10, canReplace = step === 3) => {
        decision({step, rollback, canReplace, token: step, seconds, action: step === 3 ? "Restart" : "Keep firmware",
            version: step === 4 ? "0.1.0+35" : "0.1.0+34", windowId: id,
            rollbackNote: step === 4 ? "Rollback restarts the keyboard." : "",
            warning: step === 1 ? "Check this" : "",
            title: "Step " + step, description: "Description", detail: "Detail"}, choice => outcomes.push(choice));
        assert.equal(field(".rollback-note").textContent, step === 4 ? "Rollback restarts the keyboard." : "");
        assert.equal(steps["aria-label"], "Step " + step + " of 4");
        assert.deepEqual(steps.children.filter(item => item["aria-current"] === "step"), [steps.children[step - 1]]);
    };
    // Enter accepts the exact warning once, never a partial statement or IME selection.
    show(1);
    const acknowledgement = field("input");
    const keyDown = acknowledgement.onkeydown;
    let clicks = 0;
    field(".primary").click = function () { clicks++; this.onclick(); };
    function enter(options = {}) {
        const event = {key: "Enter", preventDefault() { this.prevented = true; },
            stopPropagation() { this.stopped = true; }, ...options};
        keyDown(event);
        return event.prevented && event.stopped;
    }
    assert(enter());
    acknowledgement.value = "Check thi";
    acknowledgement.oninput();
    assert(enter());
    acknowledgement.value = field("strong").textContent;
    assert(enter()); // A disabled button must stay inert.
    acknowledgement.oninput();
    assert(!enter({key: "Tab"}));
    assert(!enter({isComposing: true}));
    assert(!enter({keyCode: 229}));
    assert(enter({repeat: true}));
    acknowledgement.value += " ";
    assert(enter()); // Recheck the value even if the button still looks enabled.
    assert(dialog.open && !clicks && !outcomes.length);
    acknowledgement.value = field("strong").textContent;
    acknowledgement.oninput();
    assert(enter());
    enter();
    assert(!dialog.open && clicks === 1);
    assert.deepEqual(outcomes.splice(0), ["accept"]);

    show(1);
    assert(field(".dfu-versions").hidden);
    assert.equal(focused, "input");
    assert.equal(field("strong").textContent, "Check this");
    assert(field(".primary").disabled);
    field("input").value = field("strong").textContent;
    field("input").oninput();
    assert(!field(".primary").disabled);
    enter(); // The previous dialog's handler must not accept the new one.
    assert(dialog.open && clicks === 1);
    field(".primary").onclick();
    storage.set("minimi.dfu.versions", JSON.stringify({windowId: id, installed: "0.1.0+34", selected: "0.1.0+35"}));
    // Only a matching, still-open upload can transition to automatic restart.
    const stale = [];
    const automatic = {step: 3, seconds: 10, windowId: id};
    decision(automatic, result => stale.push(result));
    dialog.open = true;
    dialog.dataset.completedWindow = "0000000000000000";
    decision(automatic, result => stale.push(result));
    assert.deepEqual(stale, ["cancel", "cancel"]);
    dialog.dataset.completedWindow = id;
    field("input").disabled = true;
    field(".dfu-versions").textContent = "0.1.0+34 → 0.1.0+35";
    context.module.exports.prompt({stage: "uploaded"});
    assert(dialog.open);
    show(3);
    assert.equal(restart.className, "active");
    assert.equal(upload.lastElementChild.textContent, "Done");
    assert.equal(restart.lastElementChild.textContent, "Pending");
    assert.equal(field("progress").value, 0);
    assert(field(".rollback").hidden);
    assert.equal(field(".dfu-versions").textContent, "0.1.0+34 → 0.1.0+35");
    assert.equal(focused, ".close");
    assert.equal(field(".primary").textContent, "Restart");
    assert.equal(field(".primary").counter.textContent, "10 s");
    assert.equal(field(".close").textContent, "Cancel");
    now += 5300;
    tick();
    assert.equal(field("progress").value, 5.3);
    assert.equal(field(".primary").counter.textContent, "5 s");
    assert.equal(field(".primary").counter.style.width, "29px");
    field(".close").onclick();
    now += 5000;
    tick();
    assert.deepEqual(outcomes, ["accept", "cancel"]);
    // Neither a late tick nor a queued Restart click may override the user's decision.
    for (const choice of ["discard", "replace"]) {
        for (const seconds of [0, 10]) {
            dialog.open = !!seconds;
            show(3, false, seconds);
            const previousRestart = field(".primary").onclick;
            const button = field("." + choice);
            assert(!button.hidden);
            button.onclick();
            now += 11000;
            tick();
            previousRestart();
            assert(!dialog.open);
            assert.equal(outcomes.pop(), choice);
            assert.deepEqual(outcomes, ["accept", "cancel"]);
        }
    }
    show(3, false, 0, false);
    assert(!field(".discard").hidden);
    assert(field(".replace").hidden && !field(".replace").onclick);
    closeDecision();
    show(3, true, 0);
    assert.equal(upload.lastElementChild.textContent, "Done");
    assert.equal(restart.lastElementChild.textContent, "Pending");
    assert.equal(field("progress").value, field("progress").max);
    assert.equal(field(".dfu-versions").textContent, "0.1.0+34 → 0.1.0+35");
    closeDecision();
    dialog.open = true;
    show(3);
    now += 10000;
    tick();
    show(4);
    assert.deepEqual(field(".dfu-versions").children.map(slot => slot.textContent), ["0.1.0+34", "0.1.0+35"]);
    assert.equal(field(".dfu-versions").textContent, "0.1.0+34 → 0.1.0+35");
    assert.equal(focused, ".close");
    assert.equal(field("progress").value, 0);
    now += 9999;
    tick();
    assert.equal(field("progress").value, 9.999);
    assert.equal(field(".close").textContent, "Cancel");
    assert.equal(field(".close").counter.textContent, "1 s");
    assert.equal(field(".primary").textContent, "Keep firmware");
    now++;
    tick();
    assert.deepEqual(outcomes, ["accept", "cancel", "accept", "cancel"]);
    show(4, false);
    assert(field(".rollback").hidden && !field(".rollback").onclick);
    show(4);
    assert(!field(".rollback").hidden);
    field(".rollback").onclick();
    now += 10000;
    tick();
    assert.equal(outcomes.pop(), "rollback");
    assert.equal(outcomes.length, 4);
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
    closeDecision();
    dialog.open = true;
    show(3);
    closeDecision();
    now += 10000;
    tick();
    assert.equal(outcomes.length, 4);
    const primary = field(".primary"), close = field(".close"), input = field("input");
    function assertEnded() {
        assert(dialog.open && primary.hidden && primary.disabled && input.disabled);
        assert.equal(close.textContent, "Close");
        assert(!close.disabled && output.className === "error");
        assert.equal(field("time").textContent, "");
    }
    for (const reason of ["timeout", "idle", "no_service"]) {
        const events = [];
        prompt({stage: "upload_select", seconds: 1});
        context.module.exports.show(id, "0.1.0+34", false, null, event => events.push(event));
        assert(!primary.hidden && primary.disabled && close.textContent === "Cancel");
        let settle;
        input.files = [{name: "late.bin", size: 1024, arrayBuffer: () => new Promise(done => { settle = done; })}];
        const pending = input.onchange();
        if (reason === "timeout") {
            now += 1000;
            tick();
        } else prompt({stage: reason, seconds: 0});
        assertEnded();
        settle(new Uint8Array(1024).buffer);
        await pending;
        prompt({stage: "upload_select", seconds: 10});
        assertEnded();
        assert.match(output.textContent, reason === "no_service" ? /unavailable/ : /window is closed/);
        close.onclick();
        assert.deepEqual(events, ["cancelled"]);
    }
    show(3, true, 0);
    assert(!primary.hidden && primary.textContent === "Restart");
    closeDecision();
    for (const usb of [true, false]) {
        const events = [];
        context.module.exports.show("1011121314151618", "0.1.0+34", usb, null, event => events.push(event));
        assert.equal(field(".file-name").textContent, "or drag & drop here");
        assert.equal(field("h3").textContent, "Upload");
        assert.equal(field(".primary").textContent, "Upload");
        assert(!primary.hidden && close.textContent === "Cancel");
        assert(field(".replace").hidden && !field(".replace").onclick);
        assert(field(".discard").hidden && !field(".discard").onclick);
        assert.equal(field("progress").max, 1);
        assert.equal(field("progress").value, 0);
        assert.equal(output.className, "");
        assert.equal(output.textContent, "");
        const row = field(".dfu-versions");
        assert(!row.hidden);
        assert.deepEqual(row.children.map(slot => slot.textContent), ["0.1.0+34", "pending"]);
        assert.equal(row.textContent, "0.1.0+34 → pending");
        assert(field(".primary").disabled);
        row.textContent = "0.1.0+34 → 0.1.0+35";
        field(".file-name").textContent = "previous.bin";
        field("input").files = [];
        await field("input").onchange();
        assert.equal(output.className, "error");
        assert.equal(field(".file-name").textContent, "or drag & drop here");
        assert.equal(row.textContent, "0.1.0+34 → pending");
        assert(field(".primary").disabled);
        assert.deepEqual(events, []);
        if (usb) field(".close").onclick();
        else dialog.oncancel({preventDefault() {}});
        assert.deepEqual(events, ["cancelled"]);

        if (!firmware) continue;
        const client = context.module.exports;
        const timer = field("time");
        client.prompt({stage: "upload_select", seconds: 180});
        assert.equal(timer.textContent, "3:00 left to choose file and upload");
        now += 179000;
        tick();
        assert.equal(timer.textContent, "0:01 left to choose file and upload");
        now += 1000;
        tick();
        assert.equal(timer.textContent, "");
        client.prompt({stage: "upload_select", seconds: 180});
        context.navigator = {bluetooth: {
            async requestDevice() { throw new DOMException("Cancelled", "NotFoundError"); }
        }};
        let authorize = false, preparing;
        const send = async request => {
            assert.deepEqual([...request.subarray(0, 5)], [0x08, 0x41, 0x4b, 0x54, 1]);
            if (usb && !authorize) throw new Error("USB unavailable");
            if (request[5] === 10) {
                preparing = [slot.className, upload.className];
                throw new Error("No first reply");
            }
            const reply = request.slice();
            reply[7] = 0;
            return reply;
        };
        const windowId = usb ? "1011121314151619" : id;
        const notices = [];
        const openWindow = key => client.show(key, "0.0.0+0", usb, send, event => notices.push(event), target);
        openWindow(windowId);
        dialog.open = true;
        for (const [files, reason] of [
            [[new File([], "wrong.uf2")], "Firmware updates require a signed .bin file."],
            [[new File([], "a.bin"), new File([], "b.bin")], "Vial can check only one firmware file at a time."],
            [[new File([], "empty.bin")], "The file is too small to contain signed firmware."],
        ]) {
            input.files = files;
            await input.onchange();
            assert.equal(output.textContent, reason);
            assert.equal(output.className, "error");
            assert(field(".primary").disabled && !input.disabled && !field(".close").disabled);
            assert(!primary.hidden && close.textContent === "Cancel");
        }
        input.files = [new File([firmware], "update.signed.bin")];
        await input.onchange();
        assert.equal(output.className, "ready");
        assert.equal(output.textContent, "Ready to upload.");
        assert(!field(".primary").disabled);
        const previous = input.files;
        const drag = {dataTransfer: {types: ["Files"], files: []}, target: field(".file-name"),
            preventDefault() { this.prevented = true; }};
        dialog.ondragover(drag);
        assert(zone.highlighted && drag.dataTransfer.dropEffect === "copy");
        dialog.ondragleave({relatedTarget: input});
        assert(zone.highlighted);
        dialog.ondragleave({relatedTarget: field("h3")});
        assert(!zone.highlighted);
        drag.target = field("h3");
        drag.dataTransfer.files = [new File([], "outside.bin")];
        dialog.ondragover(drag);
        assert(!zone.highlighted && drag.dataTransfer.dropEffect === "none");
        drag.prevented = false;
        dialog.ondrop(drag);
        assert(drag.prevented && input.files === previous && !field(".primary").disabled);
        const pending = field(".primary").onclick();
        assert(input.disabled && field(".primary").disabled);
        assert(!primary.hidden && close.textContent === "Stop");
        drag.target = input;
        dialog.ondrop(drag);
        assert.equal(input.files, previous);
        assert.equal(timer.textContent, "");
        client.prompt({stage: "upload_select", seconds: 179});
        assert.equal(timer.textContent, "");
        assert.equal(output.className, "");
        await pending;
        assert.deepEqual(notices, []);
        assert.equal(output.className, "error");
        assert(!input.disabled && !field(".primary").disabled);
        assert(!primary.hidden && close.textContent === "Cancel" && timer.textContent);
        assert(checklist.hidden);
        if (usb) {
            authorize = true;
            await field(".primary").onclick();
            assert.deepEqual(preparing, ["active", "pending"]);
            assert(!checklist.hidden);
            assert.equal(slot.className, "error");
            assert.equal(upload.className, "pending");
            assert.equal(restart.className, "pending");
            assert.equal(output.textContent, "No first reply");
            assertEnded();
        } else {
            assert.match(output.textContent, /No keyboard selected/);
            field(".close").onclick();
            client.prompt({stage: "upload_select", seconds: 57});
            openWindow(windowId);
            field(".close").onclick();
            assert(!notices.includes("cancelled"));
            openWindow("1011121314151620");
            field(".close").onclick();
            assert.equal(notices.at(-1), "cancelled");
            openWindow("1011121314151621");
            dialog.open = true;
            client.prompt({stage: "no_service", seconds: 0});
            assert(input.disabled && field(".primary").disabled);
            assert.match(output.textContent, /BLE update service is unavailable/);
            assert.equal(output.className, "error");
            assertEnded();
        }
        close.onclick();

        const choose = async callback => {
            client.prompt({stage: "upload_select", seconds: 1});
            client.show(windowId, "0.0.0+0", usb, callback, event => notices.push(event), target);
            input.files = [new File([firmware], "update.signed.bin")];
            await input.onchange();
            assert(!primary.hidden && !primary.disabled && close.textContent === "Cancel");
        };
        // A suspended tab can miss the last tick. Do not send BeginUpload.
        await choose(() => assert.fail("Expired upload"));
        now += 1001;
        await primary.onclick();
        assertEnded();
        close.onclick();
        // A mismatched reply is inconclusive. A matching rejection ends this
        // attempt, even if the Bluetooth chooser was cancelled first.
        let wrongSequence = true;
        await choose(async request => {
            await Promise.resolve();
            const reply = request.slice();
            if (wrongSequence) reply[6]++;
            reply[7] = 1;
            return reply;
        });
        await primary.onclick();
        assert(!primary.hidden && !primary.disabled && close.textContent === "Cancel");
        assert.match(output.textContent, /could not verify/);
        wrongSequence = false;
        await primary.onclick();
        assertEnded();
        assert.match(output.textContent, /denied upload authorization/);
        close.onclick();

        if (usb) {
            await choose(async request => {
                if (request[5] === 10) {
                    now += 181000;
                    client.prompt({stage: "upload_select", seconds: 0});
                    assert(!primary.hidden && close.textContent === "Stop");
                    close.onclick();
                    throw new Error("Stopped");
                }
                const reply = request.slice();
                reply[7] = 0;
                return reply;
            });
            await primary.onclick();
            assertEnded();
            assert.equal(slot.lastElementChild.textContent, "Stopped");
        } else {
            const edgeId = "1011121314151622";
            client.prompt({stage: "upload_select", seconds: 1});
            client.show(edgeId, "0.0.0+0", false, send, event => notices.push(event), target);
            input.files = [new File([firmware], "update.signed.bin")];
            await input.onchange();
            const edgeClick = primary.onclick();
            now += 1200; // Chooser cancelled after the old timer but before the new status.
            await edgeClick;
            assert(!primary.hidden && !primary.disabled && close.textContent === "Cancel");
            assert.equal(timer.textContent, "");
            client.prompt({stage: "upload_select", seconds: 57});
            assert.match(timer.textContent, /^0:57 /);
            await primary.onclick();
            assert.match(timer.textContent, /^0:57 /); // Retrying must not extend the grace period.
            now += 57000;
            tick();
            assertEnded();
            close.onclick();

            // A browser discovery miss can occur while the firmware still
            // accepts this window. Retry only on click and check the peer again.
            let attempts = 0;
            const missing = async () => { throw new DOMException("missing", "NotFoundError"); };
            const server = {getPrimaryService: missing};
            context.navigator.bluetooth.requestDevice = async () => ({gatt: {connect: async () => server}});
            await choose(request => {
                assert.equal(request[5], 13);
                assert.equal(Buffer.from(request.subarray(8, 16)).toString("hex"), windowId);
                attempts++;
                return send(request);
            });
            const selected = input.files[0];
            await primary.onclick();
            assert.match(output.textContent, /service not found.*No image sent/);
            assert(!primary.hidden && !primary.disabled && !input.disabled && close.textContent === "Cancel");
            assert.equal(input.files[0], selected);
            assert.equal(attempts, 1);

            server.getPrimaryService = async () => ({
                async getCharacteristic(uuid) {
                    assert(uuid.startsWith("64ea")); // Only the window ID, never SMP.
                    return {readValue: async () => new DataView(new ArrayBuffer(8))};
                }
            });
            client.prompt({stage: "upload_select", seconds: 35});
            await primary.onclick();
            assert.match(output.textContent, /Wrong keyboard/);
            assert.match(timer.textContent, /^0:35 /);
            assert(!primary.disabled && checklist.hidden);

            server.getPrimaryService = async () => {
                client.prompt({stage: "no_service", seconds: 0});
                return missing();
            };
            await primary.onclick();
            assert.equal(attempts, 3);
            assertEnded();
            assert.match(output.textContent, /BLE update service is unavailable/);
        }
        close.onclick();
    }
}

async function test() {
    const firmware = process.argv[2] && fs.readFileSync(process.argv[2]);
    const target = process.argv[3] || firmware?.subarray(512, 528).toString("hex");
    await decisions(firmware, target);
    const store = new Map();
    global.sessionStorage = {
        setItem: (key, val) => store.set(key, val),
        getItem: key => store.get(key) ?? null,
        removeItem: key => store.delete(key)
    };
    const request = (op, win, token) => {
        const data = new Uint8Array(32);
        data[5] = op;
        data.fill(win, 8, 16);
        if (token) data.set(token, 16);
        client.attachTrialReceipt(data);
        return data.slice(16);
    };
    const zero = new Uint8Array(16);
    const receipt = request(11, 1);
    assert.notDeepEqual(receipt, zero);
    assert.deepEqual(request(12, 2), zero);
    assert.deepEqual(request(12, 1), receipt);
    assert.deepEqual(request(14, 2), zero);
    assert.deepEqual(request(14, 1), receipt);
    const grant = new Uint8Array(16).fill(37);
    assert.deepEqual(request(12, 1, grant), grant);
    assert.deepEqual(request(14, 1, grant), grant);
    assert.equal(client.takeRestart(), null);
    client.rememberRestart({vendorId: 0xa1ca, productId: 0xa546});
    const saved = client.takeRestart();
    assert.equal(saved.productId, 0xa546);
    assert.equal(saved.id, "1-1-1-1-1-1-1-1");
    assert.equal(client.takeRestart(), null);
    class Device extends EventTarget {
        state = 4;
        async sendReport(_, report) {
            if (report[0] === 0xfe) {
                const id = new Uint8Array(32);
                id[4] = 1;
                id.set([65, 75, 84, 1], 16);
                new DataView(id.buffer).setUint32(20, this.flags ?? (1 << 26), true);
                this.dispatchEvent(Object.assign(new Event("inputreport"), {data: new DataView(id.buffer)}));
                return;
            }
            assert.deepEqual([...report.subarray(0, 8)], [0x08, 0x41, 0x4b, 0x54, 1, 7, 0, 255]);
            report.set([0, 0, 0, this.state], 7);
            report.fill(1, 24);
            this.dispatchEvent(Object.assign(new Event("inputreport"), {data: new DataView(report.buffer)}));
        }
    }
    assert(await client.matchesTrial(new Device(), saved.id));
    assert(!await client.matchesTrial(Object.assign(new Device(), {flags: 8}), saved.id));
    assert(!await client.matchesTrial(Object.assign(new Device(), {flags: 1 << 25}), saved.id));
    assert(await client.matchesTrial(Object.assign(new Device(), {flags: (1 << 26) | (1 << 25) | 8}), saved.id));
    assert(await client.matchesTrial(Object.assign(new Device(), {state: 11}), saved.id));
    assert(!await client.matchesTrial(Object.assign(new Device(), {flags: 1 << 24}), saved.id));
    assert(!await client.matchesTrial(Object.assign(new Device(), {flags: (1 << 26) | (1 << 25)}), saved.id));
    for (const state of [1, 2, 3, 5]) // Only a running trial can complete reconnection.
        assert(!await client.matchesTrial(Object.assign(new Device(), {state}), saved.id));
    assert(!await client.matchesTrial(new Device(), "wrong"));
    client.clearTrialReceipt();
    assert.deepEqual(request(12, 1), zero);
    delete global.sessionStorage;
    assert.deepEqual(request(11, 1), zero);
    const bytes = new Uint8Array(firmware ?? 256123);
    // MCUboot encodes major, minor, revision and build in the image header.
    const header = new Uint8Array(28);
    header.set([0, 1, 0, 0, 17, 0, 0, 0], 20);
    assert.equal(client.checkVersion(header, "0.1.0+16"), "0.1.0+17");
    assert.throws(() => client.checkVersion(header, "0.1.0+17"), /already installed/);
    let displayed;
    assert.throws(() => client.checkVersion(header, "0.1.0+18", label => { displayed = label; }), /older/);
    assert.equal(displayed, "0.1.0+17");
    assert.throws(() => client.checkVersion(header, "0.2.0+1"), /older/);
    assert.throws(() => client.checkVersion(header, "Not reported"), /installed/);
    header.set([1, 0, 1, 2, 1, 0, 0, 1], 20);
    assert.equal(client.checkVersion(header, "0.9.0+99"), "1.0.513+16777217");
    assert.equal(client.checkVersion(header, "1.0.513+99"), "1.0.513+16777217");

    if (firmware) {
        assert.deepEqual(await client.readImage(file(bytes), target), bytes);
        await assert.rejects(client.readImage(file(bytes), "aa".repeat(16)), /does not match the keyboard’s bootloader/);
        await assert.rejects(client.readImage(file(bytes)), /valid update target/);
        const corrupt = bytes.slice();
        corrupt[515] ^= 1;
        await assert.rejects(client.readImage(file(corrupt)), /do not match the stored checksum/);
        await assert.rejects(client.readImage(file(bytes.slice(0, -1))), /incomplete or damaged/);
    }
    await assert.rejects(client.readImage(file(new Uint8Array(1024))), /supported MCUboot format/);
    await assert.rejects(client.readImage(file(new Uint8Array(0x5f001))), /380 KiB limit/);
    await assert.rejects(client.readImage(file(new Uint8Array(516))), /too small/);
    await assert.rejects(client.readImage({size: 1024, async arrayBuffer() { throw new Error("private path"); }}),
        /Vial could not open this firmware file/);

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
        assert.deepEqual([...data.subarray(0, 8)], [0x08, 0x41, 0x4b, 0x54, 1, 10, reports++ % 256, 255]);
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
