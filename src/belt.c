/* SPDX-License-Identifier: GPL-3.0-or-later
 * belt.c - Sony's updater as the way back (belt.h). BELT chooses what this helper does:
 *   0 look    reads only: is the belt off, is the updater whole, what is on its partition
 *   1 trial   puts the belt on, reads the places it changed as they are on the memory, and takes it off. A few seconds in all
 *   2 on      puts it on and leaves it: the next start is Sony's updater, which writes the whole system again from the card
 *   3 off     takes it off
 *   4 place   writes in the camera's settings where the card is, with Sony's own function, as the menu does before an update */
#include "belt.h"

#if BELT == 0
static void belt_name(void *to, const uint8_t e[32], int64_t at, int beyond) {
    (void)at;
    out_s((const char *)to);
    out_raw((const char *)e, 11);
    out_s(e[11] & 0x10 ? " folder" : "");
    out_s(beyond ? " beyond" : "");
    out_num(" ", (int64_t)((uint32_t)e[28] | (uint32_t)e[29] << 8 | (uint32_t)e[30] << 16 | (uint32_t)e[31] << 24));
}
static void names(const char *disk, const char *folder, const char *label) {
    struct fat f;
    struct fat_entry e;
    out_s("--- "); out_s(disk); out_s(" "); out_s(folder ? folder : "root"); out_s(" ---\n");
    if (!fat_open(&f, disk)) { out_s("(cannot be read as expected)\n"); return; }
    if (!folder) (void)fat_walk(&f, 0, belt_name, (void *)(uintptr_t)label);
    else if (fat_find(&f, 0, folder, &e) && e.found == 1 && e.folder && fat_valid(&f, e.first)) (void)fat_walk(&f, e.first, belt_name, (void *)(uintptr_t)label);
    else out_s("(not there)\n");
    close(f.fd);
}
static void body(void) {
    struct belt b;
    belt_look(&b);
    belt_say(&b);
    names(BELT_DISK, "UPDATER    ", "  ");
    names(BELT_UPDATER, 0, "  ");
    names(BELT_UPDATER, "BOOT       ", "  ");
    const int whole = updater_whole(), card = belt_card();
    uint8_t kept = 0;
    if (belt_setting(0x4B0001u, &kept, 1) == 1) out_num("what the updater does with the user's settings (2: it keeps them): ", kept);
    if (belt_is_off(&b)) belt_photo("carpeta", "carpeta_cruda", "carpeta_desde_todo", "version", "version_cruda");
    out_s(!whole || !belt_is_off(&b) || card < 0 ? "!! the belt cannot be used here\n" : card ? "the belt can be used here\n" : "the belt can be used here, after the place of the card is written\n");
    out_s("OUTCOME: BELT_LOOK_DONE\n");
}
RUN_HELPER("66", "the way back through Sony's updater, reads only", body)
#elif BELT == 1
static void body(void) {
    if (!belt_on()) return;
    belt_photo("carpeta_puesto", "carpeta_puesto_cruda", "carpeta_puesto_desde_todo", "version_puesto", "version_puesto_cruda");
    if (!belt_off()) return;
    belt_photo("carpeta", "carpeta_cruda", "carpeta_desde_todo", "version", "version_cruda");
    out_s("OUTCOME: BELT_TRIAL_DONE\n");
}
RUN_HELPER("65", "belt on and off", body)
#elif BELT == 2
static void body(void) { if (belt_on()) out_s("OUTCOME: BELT_ON_DONE\n"); }
RUN_HELPER("64", "belt on, and left on", body)
#elif BELT == 4
/* In the camera's application, where this runs, and in libbackup.so. Weak: without them this helper loads and does nothing. */
extern int Backup_read(uint32_t id, void *to) __attribute__((weak));
extern int Backup_write(uint32_t part, uint32_t id, const void *from) __attribute__((weak));
extern int Backup_sync_subsystem(uint32_t part) __attribute__((weak));
static void body(void) {
    static uint8_t now[64], want[24];
    int card = belt_card();
    if (card < 0) { out_s("!! ABORT: the settings are not as expected: nothing written\n"); return; }
    if (!card) {
        if (!Backup_read || !Backup_write || !Backup_sync_subsystem) { out_s("!! ABORT: Sony's functions for the settings are not here: nothing written\n"); return; }
        const int n = Backup_read(BELT_PLACE, now);
        out_num("bytes of that setting, says the camera: ", n);
        if (n != 24) { out_s("!! ABORT: that is not the setting expected: nothing written\n"); return; }
        for (unsigned i = 0; i < sizeof(BELT_CARD); i++) want[i] = BELT_CARD[i];
        out_num("written: ", Backup_write(BELT_PLACE >> 16, BELT_PLACE, want));
        out_num("to the flash: ", Backup_sync_subsystem(BELT_PLACE >> 16));
        for (int t = 0; t < 10 && card != 1; t++) { usleep(500000u); sys_sync(); card = belt_card(); }
        if (card != 1) { out_s("!! the flash does not have it yet. Nothing else was touched\n"); return; }
    }
    out_s("OUTCOME: BELT_PLACE_DONE\n");
}
RUN_HELPER("60", "the place of the card, for Sony's updater", body)
#else
static void body(void) { if (belt_off()) out_s("OUTCOME: BELT_OFF_DONE\n"); }
RUN_HELPER("63", "belt off", body)
#endif
