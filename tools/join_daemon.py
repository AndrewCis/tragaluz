# SPDX-License-Identifier: GPL-3.0-or-later
"""Join src/daemon_parts.c (ours) with the hardware layer of OpenGate Studio, copied as it is, into src/opengated.c."""
import pathlib,re
R=pathlib.Path(__file__).resolve().parents[1]; U=(R/'upstream/studio_repo/persistent/common/opengated.c').read_text(encoding='utf8')
def cut(a,b,inc=False):
    i=U.index(a); j=U.index(b,i+len(a)); return U[i:j+(len(b) if inc else 0)]
seg=[]
seg.append(cut('#define OG_OSD_W  ','#define OG_POLL_US'))
seg.append(cut('typedef int (*osal_valloc_fn)','static uint8_t   g_start_state'))
hw=cut('static int find_sd_or_setting_file','static int check_override')
seg.append(cut('static uint32_t load_le32','static int find_sd_or_setting_file')+hw)
io=cut('static int load_sony_libs','#if OG_HAS_DMMWB\n/* Verify DmmCfg')
# a button that cannot be read, or not found (this camera always has it in its table), is not a button that is up
KEY="""    for (int i = 0; i < im->key_count; i++) {
        uint32_t v = 0;
        if (im_read_u32(fd_mem, im->key_addrs[i], &v) == 0 && (v == 1u || v == 2u)) {
            return 1;
        }
    }
    return 0;
"""; assert io.count(KEY)==1
io=io.replace(KEY,"""    int blind = 0;
    for (int i = 0; i < im->key_count; i++) {
        uint32_t v = 0;
        if (im_read_u32(fd_mem, im->key_addrs[i], &v) != 0) blind = 1;
        else if (v == 1u || v == 2u) return 1;
    }
    return blind || !im->key_count ? -1 : 0;
""")
seg.append(io)
osd=cut('static void dcache_clean_range','static void write_status_file')
G="{'G',{0x0e,0x11,0x10,0x17,0x11,0x11,0x0f}},"; assert osd.count(G)==1
osd=osd.replace(G,G+" {'I',{0x0e,0x04,0x04,0x04,0x04,0x04,0x0e}},")
M='sm == OG_SYSMODE_MOVIE) break;'; assert osd.count(M)==1
osd=osd.replace(M,'OG_PILL_OFF(sm)) break;')             # not while filming, and not while it is being switched off either
seg.append(osd)
ram=cut('static int ram_dir_writable','/* Read-only live verification')
probe=cut('    {\n        static uint64_t vaddr[1024];','    ctx_close(&ctx);\n    fprintf(fp, "PROBE_DONE')
dm=cut('static void daemonize(void)','static int ae_pre_write(void)')
bt=cut('static long long read_boot_time(void)','int main(int argc')
for n,s in (('defs',seg[0]),('types',seg[1]),('files',seg[2]),('hw',seg[3]),('osd',seg[4]),('ram',ram),('probe',probe),('daemonize_card',dm),('boot_time',bt)):
    print(n,len(s.splitlines()))
new=(R/'src/daemon_parts.c').read_text(encoding='utf8')
m={'DEFS':seg[0],'TYPES':seg[1],'FILES':seg[2],'HW':seg[3],'OSD':seg[4],'RAM':ram,'PROBE':probe,'CARD':dm,'BOOT_TIME':bt}
def sub(x): return m.pop(x[1]).rstrip('\n')+'\n'
out=re.sub(r'/\*@(\w+)@\*/\n',sub,new)
assert not m,m.keys()
NAME=' * opengated.c - resident open-gate program'; assert out.count(NAME)==1
out=out.replace(NAME,' * JOINED by tools/join_daemon.py at each build: change src/daemon_parts.c, not this file.\n'+NAME)
(R/'src/opengated.c').write_text(out,encoding='utf8',newline='\n'); print('lines',len(out.splitlines()))
