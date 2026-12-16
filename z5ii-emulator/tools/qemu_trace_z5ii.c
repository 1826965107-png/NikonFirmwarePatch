/* SPDX-License-Identifier: GPL-2.0-or-later
 * Read-only Z5 II trace and register probe for offline QEMU research.
 */
#if defined(__linux__) && !defined(_POSIX_C_SOURCE)
#define _POSIX_C_SOURCE 200809L
#endif

#include <glib.h>
#include <inttypes.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <qemu-plugin.h>

QEMU_PLUGIN_EXPORT int qemu_plugin_version = QEMU_PLUGIN_VERSION;

#define MAX_CPUS 16

typedef struct {
    struct qemu_plugin_register *x[4];
    bool x_present[4];
    struct qemu_plugin_register *x8;
    bool x8_present;
    struct qemu_plugin_register *lr;
    bool lr_present;
} CpuRegisters;

static CpuRegisters cpu_registers[MAX_CPUS];
static GMutex output_lock;

static void vcpu_init(unsigned int cpu_index, void *userdata)
{
    (void)userdata;
    if (cpu_index >= MAX_CPUS) {
        return;
    }

    GArray *list = qemu_plugin_get_registers();
    if (list == NULL) {
        return;
    }
    for (guint i = 0; i < list->len; i++) {
        qemu_plugin_reg_descriptor *descriptor =
            &g_array_index(list, qemu_plugin_reg_descriptor, i);
        for (unsigned int reg = 0; reg < 4; reg++) {
            char name[4];
            snprintf(name, sizeof(name), "x%u", reg);
            if (g_strcmp0(descriptor->name, name) == 0) {
                cpu_registers[cpu_index].x[reg] = descriptor->handle;
                cpu_registers[cpu_index].x_present[reg] = true;
            }
        }
        if (g_strcmp0(descriptor->name, "x8") == 0) {
            cpu_registers[cpu_index].x8 = descriptor->handle;
            cpu_registers[cpu_index].x8_present = true;
        }
        if (g_strcmp0(descriptor->name, "x30") == 0 ||
            g_strcmp0(descriptor->name, "lr") == 0) {
            cpu_registers[cpu_index].lr = descriptor->handle;
            cpu_registers[cpu_index].lr_present = true;
        }
    }
    g_array_free(list, TRUE);
}

static bool read_register_value(struct qemu_plugin_register *reg, bool present,
                                uint64_t *value)
{
    if (!present) {
        return false;
    }
    GByteArray *bytes = g_byte_array_new();
    bool ok = qemu_plugin_read_register(reg, bytes) &&
              (bytes->len == 4 || bytes->len == 8);
    if (ok) {
        *value = 0;
        for (guint i = 0; i < bytes->len; i++) {
            *value |= (uint64_t)bytes->data[i] << (8 * i);
        }
    }
    g_byte_array_unref(bytes);
    return ok;
}

static void format_register(char *out, size_t size,
                            struct qemu_plugin_register *reg, bool present)
{
    uint64_t value;
    if (read_register_value(reg, present, &value)) {
        snprintf(out, size, "0x%016" PRIx64, value);
    } else {
        snprintf(out, size, "unavailable");
    }
}

static void trace_hit(unsigned int cpu_index, void *opaque)
{
    if (cpu_index >= MAX_CPUS) {
        return;
    }
    uint64_t pc = (uint64_t)(uintptr_t)opaque;
    char x0[24], x1[24], x2[24], x3[24], x8[24], lr[24];
    format_register(x0, sizeof(x0), cpu_registers[cpu_index].x[0],
                    cpu_registers[cpu_index].x_present[0]);
    format_register(x1, sizeof(x1), cpu_registers[cpu_index].x[1],
                    cpu_registers[cpu_index].x_present[1]);
    format_register(x2, sizeof(x2), cpu_registers[cpu_index].x[2],
                    cpu_registers[cpu_index].x_present[2]);
    format_register(x3, sizeof(x3), cpu_registers[cpu_index].x[3],
                    cpu_registers[cpu_index].x_present[3]);
    format_register(x8, sizeof(x8), cpu_registers[cpu_index].x8,
                    cpu_registers[cpu_index].x8_present);
    format_register(lr, sizeof(lr), cpu_registers[cpu_index].lr,
                    cpu_registers[cpu_index].lr_present);

    char line[384];
    snprintf(line, sizeof(line),
             "Z5_HIT cpu=%u pc=0x%" PRIx64 " x0=%s x1=%s x2=%s x3=%s x8=%s lr=%s\n",
             cpu_index, pc, x0, x1, x2, x3, x8, lr);
    g_mutex_lock(&output_lock);
    qemu_plugin_outs(line);

    if (pc == 0x40ca8368 || pc == 0x40ca7fa4) {
        uint64_t descriptor = 0;
        bool have_descriptor = read_register_value(cpu_registers[cpu_index].x[1],
                                                   cpu_registers[cpu_index].x_present[1],
                                                   &descriptor);
        if (have_descriptor) {
            GByteArray *address_bytes = g_byte_array_new();
            if (qemu_plugin_read_memory_vaddr(descriptor + 4, address_bytes, 4) &&
                address_bytes->len == 4 &&
                address_bytes->data[0] == 0x48 && address_bytes->data[1] == 0) {
                GByteArray *data = g_byte_array_new();
                if (qemu_plugin_read_memory_vaddr(descriptor, data, 0x20)) {
                    char hex[2 * 0x20 + 1];
                    for (guint i = 0; i < data->len; i++) {
                        snprintf(&hex[i * 2], 3, "%02x", data->data[i]);
                    }
                    snprintf(line, sizeof(line),
                             "Z5_TRANS48 pc=0x%" PRIx64 " descriptor=0x%" PRIx64 " lr=%s bytes=%s\n",
                             pc, descriptor, lr, hex);
                    qemu_plugin_outs(line);
                }
                g_byte_array_unref(data);
            }
            g_byte_array_unref(address_bytes);
        }
    }

    if (pc == 0x40c17438) {
        uint64_t request = 0, address = 0;
        bool have_request = read_register_value(cpu_registers[cpu_index].x[1],
                                                cpu_registers[cpu_index].x_present[1],
                                                &request);
        bool have_address = read_register_value(cpu_registers[cpu_index].x8,
                                                cpu_registers[cpu_index].x8_present,
                                                &address);
        if (have_request && have_address && (address & 0xffff) == 0x48) {
            GByteArray *data = g_byte_array_new();
            if (qemu_plugin_read_memory_vaddr(request, data, 0x40)) {
                char hex[2 * 0x40 + 1];
                for (guint i = 0; i < data->len; i++) {
                    snprintf(&hex[i * 2], 3, "%02x", data->data[i]);
                }
                snprintf(line, sizeof(line), "Z5_REQUEST48 request=0x%" PRIx64 " bytes=%s\n",
                         request, hex);
                qemu_plugin_outs(line);
            }
            g_byte_array_unref(data);
        }
    }
    g_mutex_unlock(&output_lock);
}

static void trace_exec(unsigned int cpu_index, void *opaque)
{
    if (cpu_index != 0) {
        return;
    }
    uint64_t pc = (uint64_t)(uintptr_t)opaque;
    char line[80];
    snprintf(line, sizeof(line), "Z5_TRACE cpu=0 pc=0x%" PRIx64 "\n", pc);
    g_mutex_lock(&output_lock);
    qemu_plugin_outs(line);
    g_mutex_unlock(&output_lock);
}

static bool is_register_hit(uint64_t pc)
{
    switch (pc) {
    case 0x40d573e4: /* call event-queue initializer */
    case 0x40d61ddc: /* event-queue initializer entry */
    case 0x40d61e08: /* store queue object into 0xa033854f8 */
    case 0x40d61fa0: /* register application event handlers */
    case 0x40ca8368: /* I2C transfer wrapper (x1=descriptor) */
    case 0x40ca7fa4: /* high-level I2C transfer submit (x1=descriptor) */
    case 0x40c17360: /* I2C transfer entry */
    case 0x40c17438: /* I2C address register write (x8=slave address) */
    case 0x40d626ac: /* previously suspected event filter entry */
    case 0x40d626d4: /* enqueue event; drops when queue is null */
    case 0x40d62010: /* registered event callback 1 */
    case 0x403ec704: /* registered event callback 2 */
    case 0x40d56110: /* construct application event */
    case 0x40d5297c: /* push application event */
    case 0x40ca85bc: /* I2C request worker entry (x1=request) */
    case 0x402cbbd8: /* display composition entry candidate A */
    case 0x402d7490: /* display composition entry candidate B */
    case 0x402cc44c: /* call display layer setter A */
    case 0x402d77ac: /* call display layer setter B */
    case 0x402b5638: /* display layer setter */
        return true;
    default:
        return false;
    }
}

static bool trace_address(uint64_t pc)
{
    return (pc >= 0x40d56c30 && pc < 0x40d56c90) ||
           (pc >= 0x40d29cd4 && pc < 0x40d2a5d8) ||
           (pc >= 0x40d59de8 && pc < 0x40d5a150) ||
           (pc >= 0x40d5d2ec && pc < 0x40d5d34c) ||
           (pc >= 0x40d333d8 && pc < 0x40d33580) ||
           (pc >= 0x40d62a84 && pc < 0x40d62d28) ||
           (pc >= 0x40d5536c && pc < 0x40d55378) ||
           (pc >= 0x40cacae8 && pc < 0x40cacc60) ||
           (pc >= 0x40c010e0 && pc < 0x40c0112c) ||
           (pc >= 0x40d62010 && pc < 0x40d620b8) ||
           (pc >= 0x40d62680 && pc < 0x40d62728) ||
           (pc >= 0x403ec704 && pc < 0x403ec7b0) ||
           (pc >= 0x40d5297c && pc < 0x40d52980) ||
           (pc >= 0x40d56110 && pc < 0x40d56118) ||
           pc == 0x40d2a5d8;
}

static void tb_translate(struct qemu_plugin_tb *tb, void *userdata)
{
    (void)userdata;
    size_t count = qemu_plugin_tb_n_insns(tb);
    for (size_t i = 0; i < count; i++) {
        struct qemu_plugin_insn *insn = qemu_plugin_tb_get_insn(tb, i);
        uint64_t pc = qemu_plugin_insn_vaddr(insn);
        if (is_register_hit(pc)) {
            qemu_plugin_register_vcpu_insn_exec_cb(
                insn, trace_hit, QEMU_PLUGIN_CB_R_REGS,
                (void *)(uintptr_t)pc);
        } else if (trace_address(pc)) {
            qemu_plugin_register_vcpu_insn_exec_cb(
                insn, trace_exec, QEMU_PLUGIN_CB_NO_REGS,
                (void *)(uintptr_t)pc);
        }
    }
}

QEMU_PLUGIN_EXPORT int qemu_plugin_install(qemu_plugin_id_t id,
                                           const qemu_info_t *info,
                                           int argc, char **argv)
{
    (void)info;
    (void)argc;
    (void)argv;
    g_mutex_init(&output_lock);
    qemu_plugin_register_vcpu_init_cb(id, vcpu_init, NULL);
    qemu_plugin_register_vcpu_tb_trans_cb(id, tb_translate, NULL);
    return 0;
}
