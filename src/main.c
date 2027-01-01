#define PY_SSIZE_T_CLEAN

#include "Python.h"

#include <stdatomic.h>
#include <emscripten.h>
#include <emscripten/threading.h>

static PyMethodDef PyQt5Methods[] = {
    {NULL, NULL, 0, NULL}
};

static struct PyModuleDef PyQt5 = {
    PyModuleDef_HEAD_INIT,
    "PyQt5",
    0,
    -1,
    PyQt5Methods
};

PyMODINIT_FUNC PyInit_PyQt5(void) {
    PyObject *mod = PyModule_Create(&PyQt5);
    PyModule_AddObject(mod, "__path__", Py_BuildValue("()"));
    return mod;
}

extern PyObject *PyInit_sip();
extern PyObject *PyInit_QtCore();
extern PyObject *PyInit_QtGui();
extern PyObject *PyInit_QtWidgets();
void execLastQApp();

static volatile int glue_error, glue_ready;
static uint8_t glue_response[32];

static PyObject * vialglue_write_device(PyObject *self, PyObject *args) {
    const uint8_t *data;
    Py_ssize_t size;

    if (!PyArg_ParseTuple(args, "y#", &data, &size))
        return NULL;

    if (size != 33)
        return NULL;

    // printf("request to send data of size %d starting with %02X %02X %02X %02X\n", size, data[0], data[1], data[2], data[3]);

    glue_ready = 0;

    EM_ASM({
        vialgluejs_write_device($0);
    }, data + 1);


    return PyLong_FromLong(33); // TODO: wait until successfully sent?
}

static PyObject * vialglue_standard_device(PyObject *self, PyObject *args) {
    EM_ASM({
        postMessage({cmd: "standard_device"});
    });
    Py_RETURN_NONE;
}

static PyObject * vialglue_close_device(PyObject *self, PyObject *args) {
    EM_ASM({
        postMessage({cmd: "close_device"});
    });
    Py_RETURN_NONE;
}

static PyObject * vialglue_read_device(PyObject *self, PyObject *args) {
    while (!glue_ready) {
        // usleep(5); // spinlock is way more responsive, esp. in matrix tester
    }

    size_t len = sizeof(glue_response);

    if (glue_error)
        len = 0;

    return PyBytes_FromStringAndSize(glue_response, len);
}

void vialglue_set_response(uint8_t *data) {
    memcpy(glue_response, data, sizeof(glue_response));

    glue_error = 0;
    glue_ready = 1;
}

void vialglue_set_response_error(uint8_t *data) {
    glue_error = 1;
    glue_ready = 1;
}

const char *g_device_desc;

void vialglue_set_device_desc(const char *s) {
    g_device_desc = s;
}

// Prepare a single optional report while the Python worker is still available.
static PyObject *vialglue_exit_release(PyObject *self, PyObject *args) {
    const uint8_t *data;
    Py_ssize_t size;
    if (!PyArg_ParseTuple(args, "y#", &data, &size))
        return NULL;
    if (size && size != 32)
        return PyErr_Format(PyExc_ValueError, "Invalid exit report size");
    EM_ASM({
        postMessage({cmd: "exit_release", data: $1 ? HEAPU8.slice($0, $0 + $1) : null});
    }, data, (int)size);
    Py_RETURN_NONE;
}

static PyObject *vialglue_host_poll(PyObject *self, PyObject *args) {
    int delay;
    if (!PyArg_ParseTuple(args, "i", &delay))
        return NULL;
    EM_ASM({
        postMessage({cmd: "host_poll", delay: $0});
    }, delay);
    Py_RETURN_NONE;
}

// The Qt worker runs a nested unlock loop. A queued Python message may
// arrive too late, so let the poller consume Close through shared memory.
static atomic_int cancel_unlock;

EMSCRIPTEN_KEEPALIVE void vialglue_cancel_unlock(void) {
    atomic_store(&cancel_unlock, 1);
}

static PyObject * vialglue_unlock_cancelled(PyObject *self, PyObject *args) {
    return PyBool_FromLong(atomic_exchange(&cancel_unlock, 0));
}

static PyObject * vialglue_dfu_prompt(PyObject *self, PyObject *args) {
    const char *stage;
    int seconds;
    const char *reference = NULL;
    if (!PyArg_ParseTuple(args, "si|z", &stage, &seconds, &reference))
        return NULL;
    if (!strcmp(stage, "unlock") || !strcmp(stage, "dfu_unlock") || !strcmp(stage, "uf2_unlock"))
        atomic_store(&cancel_unlock, 0);
    EM_ASM({
        postMessage({cmd: "dfu_prompt", stage: UTF8ToString($0), seconds: $1,
                     reference: $2 ? UTF8ToString($2) : null});
    }, stage, seconds, reference);
    Py_RETURN_NONE;
}

static PyObject * vialglue_dfu_decision(PyObject *self, PyObject *args) {
    const char *content;
    if (!PyArg_ParseTuple(args, "s", &content))
        return NULL;
    EM_ASM({
        postMessage({cmd: "dfu_decision", content: JSON.parse(UTF8ToString($0))});
    }, content);
    Py_RETURN_NONE;
}

static PyObject * vialglue_dfu_upload(PyObject *self, PyObject *args) {
    const char *window_id, *version, *target;
    int usb;
    if (!PyArg_ParseTuple(args, "ssps", &window_id, &version, &usb, &target))
        return NULL;
    EM_ASM({
        postMessage({cmd: "dfu_upload", windowId: UTF8ToString($0), version: UTF8ToString($1), usb: !!$2, target: UTF8ToString($3)});
    }, window_id, version, usb, target);
    Py_RETURN_NONE;
}

static PyObject * vialglue_unlock_start(PyObject *self, PyObject *args) {
    const uint8_t *data;
    Py_ssize_t size;
    unsigned long width, height;

    if (!PyArg_ParseTuple(args, "y#kk", &data, &size, &width, &height))
        return NULL;

    EM_ASM({
        vialgluejs_unlock_start($0, $1, $2, $3);
    }, data, size, width, height);

    return PyLong_FromLong(0);
}

static PyObject * vialglue_unlock_status(PyObject *self, PyObject *args) {
    unsigned long status;

    int hold_phase = 0;
    if (!PyArg_ParseTuple(args, "k|i", &status, &hold_phase))
        return NULL;

    EM_ASM({
        postMessage({cmd: "unlock_status", data: $0, holdPhase: $1});
    }, status, hold_phase);

    return PyLong_FromLong(0);
}

static PyObject * vialglue_unlock_done(PyObject *self, PyObject *args) {
    EM_ASM({
        postMessage({cmd: "unlock_done"});
    });

    return PyLong_FromLong(0);
}

static PyObject * vialglue_notify_ready(PyObject *self, PyObject *args) {
    EM_ASM({
        postMessage({cmd: "notify_ready"});
    });

    return PyLong_FromLong(0);
}

static PyObject* vialglue_get_device_desc(PyObject *self, PyObject *args) {
    return PyUnicode_FromString(g_device_desc);
}

static PyObject * vialglue_load_layout(PyObject *self, PyObject *args) {
    const char *restore = NULL;
    if (!PyArg_ParseTuple(args, "|s", &restore)) return NULL;
    EM_ASM({
        postMessage({cmd: "load_layout", restore: $0 ? JSON.parse(UTF8ToString($0)) : null});
    }, restore);

    return PyLong_FromLong(0);
}

static PyObject * vialglue_save_layout(PyObject *self, PyObject *args) {
    const uint8_t *data;
    int token = 0;

    if (!PyArg_ParseTuple(args, "y|i", &data, &token))
        return NULL;

    EM_ASM({
        postMessage({cmd: "save_layout", layout: UTF8ToString($0), token: $1});
    }, data, token);

    return PyLong_FromLong(0);
}

static PyObject *vialglue_save_restore_report(PyObject *self, PyObject *args) {
    const char *report;
    if (!PyArg_ParseTuple(args, "s", &report))
        return NULL;

    EM_ASM({
        postMessage({cmd: "save_restore_report", report: UTF8ToString($0)});
    }, report);
    Py_RETURN_NONE;
}

static PyObject* vialglue_fatal_error(PyObject *self, PyObject *args) {
    const char *msg;

    if (!PyArg_ParseTuple(args, "s", &msg))
        return NULL;

    EM_ASM({
        postMessage({cmd: "fatal_error", msg: UTF8ToString($0)});
    }, msg);

    return PyLong_FromLong(0);
}

static PyMethodDef VialglueMethods[] = {
    {"write_device",  vialglue_write_device, METH_VARARGS, ""},
    {"read_device",  vialglue_read_device, METH_VARARGS, ""},
    {"standard_device", vialglue_standard_device, METH_NOARGS, ""},
    {"close_device", vialglue_close_device, METH_NOARGS, ""},
    {"exit_release", vialglue_exit_release, METH_VARARGS, ""},
    {"host_poll", vialglue_host_poll, METH_VARARGS, ""},
    {"dfu_prompt", vialglue_dfu_prompt, METH_VARARGS, ""},
    {"dfu_decision", vialglue_dfu_decision, METH_VARARGS, ""},
    {"dfu_upload", vialglue_dfu_upload, METH_VARARGS, ""},
    {"unlock_start",  vialglue_unlock_start, METH_VARARGS, ""},
    {"unlock_cancelled", vialglue_unlock_cancelled, METH_NOARGS, ""},
    {"unlock_status",  vialglue_unlock_status, METH_VARARGS, ""},
    {"unlock_done",  vialglue_unlock_done, METH_VARARGS, ""},
    {"notify_ready",  vialglue_notify_ready, METH_VARARGS, ""},
    {"get_device_desc",  vialglue_get_device_desc, METH_VARARGS, ""},
    {"load_layout",  vialglue_load_layout, METH_VARARGS, ""},
    {"save_layout",  vialglue_save_layout, METH_VARARGS, ""},
    {"save_restore_report", vialglue_save_restore_report, METH_VARARGS, ""},
    {"fatal_error",  vialglue_fatal_error, METH_VARARGS, ""},
    {NULL, NULL, 0, NULL}
};


static struct PyModuleDef vialgluemodule = {
    PyModuleDef_HEAD_INIT,
    "vialglue",
    NULL,
    -1,
    VialglueMethods
};

PyMODINIT_FUNC PyInit_vialglue(void) {
    return PyModule_Create(&vialgluemodule);
}

int main(int argc, char **argv) {
    PyImport_AppendInittab("vialglue", PyInit_vialglue);
    PyImport_AppendInittab("PyQt5", PyInit_PyQt5);
    PyImport_AppendInittab("PyQt5.sip", PyInit_sip);
    PyImport_AppendInittab("PyQt5.Qt", PyInit_QtCore);
    PyImport_AppendInittab("PyQt5.QtCore", PyInit_QtCore);
    PyImport_AppendInittab("PyQt5.QtGui", PyInit_QtGui);
    PyImport_AppendInittab("PyQt5.QtWidgets", PyInit_QtWidgets);

    Py_Initialize();

    // Fix import system to accommodate the shallow PyQt5 mock module
    // Thanks to dgym @ https://stackoverflow.com/questions/39250524/programmatically-define-a-package-structure-in-embedded-python-3
    PyRun_SimpleString(
        "from importlib import abc, machinery \n" \
        "import sys\n" \
        "\n" \
        "class Finder(abc.MetaPathFinder):\n" \
        "    def find_spec(self, fullname, path, target=None):\n" \
        "        if fullname in sys.builtin_module_names:\n" \
        "            return machinery.ModuleSpec(fullname, machinery.BuiltinImporter)\n" \
        "\n" \
        "sys.meta_path.append(Finder())\n" \
    );

    PyRun_SimpleString("from PyQt5.QtWidgets import QApplication\nqtApp = QApplication([\"pyodide\"])\n");

    EM_ASM({
        postMessage({cmd: "notify_alive"});
    });
    execLastQApp();

    return 0;
}
