/* resume.c - RA43 step 2: resumable ports whose guest calls can switch
 * threads (prototype, opt-in).
 *
 * Under the framework's HLE scheduler a guest thread switch saves the thread
 * in its TCB and long-jumps to the scheduler loop, dropping every host frame,
 * a port's included. The thread later returns up its call chain by guest
 * return addresses, each dispatched again, so it arrives at the call site's
 * return address with no port frame left (RA39; jobs/bridge.md RA43).
 *
 * A resumable port keeps what it needs after such a call in guest RAM, in a
 * record in the original's own frame at the lowered $sp (the bytes the
 * original uses below its entry $sp; the callee keeps its stores in its own
 * frame, checked from the listings for each callee below):
 *
 *   +0  tag       RA_RESUME_TAG ^ record address ^ the site's return address
 *   +4  entry $ra
 *   +8  the body's live locals after the call (per port)
 *
 * The record is written before every such call and its tag cleared when the
 * call comes back to the port. A resume override at the call site's return
 * address finds a record whose tag matches its $sp and site, continues the
 * body from that call, and returns to the entry $ra with the entry $sp. A
 * site override is also consulted when the ORIGINAL function's code returns
 * there (step 1 probe); without a matching tag it declines and the original
 * continues. Nothing of the port lives on a host stack across the switch,
 * and a save state taken while the thread is switched out holds the record.
 *
 * RA_RESUME_FORCE=N (test): every Nth such call that came back normally is
 * treated as if the switch had dropped the port's frame: the port returns to
 * the dispatcher at the call site with the lowered $sp, and the resume
 * override finishes the body. N=1 sends every call through the resume path.
 * Not while a check replays the port (callrec.c).
 *
 * The three ports below are hand transforms of the decomp's NON_MATCHING
 * bodies for this prototype (step 3 generates them from the decomp's C in
 * thunk_gen.py); registers at each call are the original's (listings).
 */
#include "../guest_mem.h"
#include "../native_registry.h"
#include "../ra.h"

#include <inttypes.h>
#include <setjmp.h>
#include <stdio.h>
#include <stdlib.h>

#include "cpu_state.h"
#include "func_override.h"

#define A0 (cpu->gpr[4])
#define V0 (cpu->gpr[2])
#define V1 (cpu->gpr[3])
#define SP (cpu->gpr[29])
#define RA (cpu->gpr[31])

#define RA_RESUME_TAG 0x52413433u   /* "RA43" */

/* One call site whose callee can switch threads. */
typedef struct RaRSite {
    const char *id;          /* override id */
    uint32_t ra;             /* the jal's return address: where a resume arrives */
    uint32_t target;         /* the callee */
    uint32_t port;           /* the port's entry */
    uint32_t frame;          /* the original's frame size: entry $sp = record + frame */
    uint32_t guard[2];       /* the instruction words at ra */
    int (*resume)(struct CPUState *cpu, uint32_t rec);   /* continue the body after the call */
    uint64_t calls, forced, resumed, resumed_forced, declined;
} RaRSite;

static unsigned s_force_every;
static uint64_t s_force_count;
static uint32_t s_forced_rec;      /* the record a forced return left (to count it) */

static jmp_buf *s_force_jb;        /* the running port's or resume's force exit */
static uint32_t s_force_site_ra;

static uint32_t tag_of(uint32_t rec, uint32_t site_ra) { return RA_RESUME_TAG ^ rec ^ site_ra; }

/* Make a resumable call: record, call, clear. `rec` is the record (= the
 * lowered $sp), `locals` the body's words at +8 (n of them). */
static uint32_t rcall(struct CPUState *cpu, RaRSite *s, uint32_t rec, const uint32_t *locals, unsigned n)
{
    s->calls++;
    ra_sw(rec + 0u, tag_of(rec, s->ra));
    for (unsigned i = 0; i < n; i++) ra_sw(rec + 8u + 4u * i, locals[i]);
    const uint32_t v = ra_call(cpu, s->target, s->ra);
    if (s_force_every && s_force_jb && !ra_callrec_replaying() && ++s_force_count % s_force_every == 0u) {
        /* As if the thread had switched: leave the record for the resume. */
        s->forced++;
        s_forced_rec = rec;
        s_force_site_ra = s->ra;
        longjmp(*s_force_jb, 1);
    }
    ra_sw(rec + 0u, 0u);
    return v;
}

/* Run a body (from the entry or a resume) with the force exit armed. The
 * body returns 1 when it finished (it restored $sp and set $ra), 0 when it
 * declined (state untouched). A forced exit returns 1 with $ra = the call
 * site, so the dispatcher continues there (the resume override). */
typedef int (*RaRBody)(struct CPUState *cpu, uint32_t arg);
static int run_forceable(struct CPUState *cpu, RaRBody body, uint32_t arg)
{
    jmp_buf jb;
    jmp_buf *saved = s_force_jb;
    if (setjmp(jb)) {
        s_force_jb = saved;
        RA = s_force_site_ra;     /* $sp stays lowered: the guest is at the call site */
        return 1;
    }
    s_force_jb = &jb;
    const int r = body(cpu, arg);
    s_force_jb = saved;
    return r;
}

/* ---------------------------------------------------------------------------
 * main 0x8001947C  text  (decomp/src_nonmatching/models/main_8001947C.c)
 *
 * void func_8001947C_guest(psx_u32 text): every byte up to the terminator is
 * read once (sites 0x8001948C, 0x800194A4) and each non-zero one passed to
 * the glyph emitter func_80019030 (jal 0x8001949C, return 0x800194A4). Frame
 * 0x18. 0x80019030 can switch threads (through the CD loader: 0x8003D1A0 >
 * 0x8003DCD0 > 0x8001151C > 0x80024D3C > 0x8002536C); its stores stay in its
 * own 0x30 frame. Live after the call: text (already advanced). $v0: what the
 * last callee left (the entry's when the string is empty).
 */
static RaRSite s_site_text = {
    "ResumeText@800194A4", 0x800194A4u, 0x80019030u, 0x8001947Cu, 0x18u,
    { 0x92040000u, 0x00000000u }, NULL, 0, 0, 0, 0, 0 };

/* The loop from a byte read at `text` (the original's 0x800194A4 / entry). */
static void text_loop(struct CPUState *cpu, uint32_t rec, uint32_t text)
{
    if (!ra_span_ok(text, 1u, 1u)) ra_psx_body_stop(0x800194A4u, text, "r8");
    uint32_t ch = ra_lbu(text);
    while (ch != 0u) {
        text += 1u;
        A0 = ch;
        rcall(cpu, &s_site_text, rec, &text, 1u);
        if (!ra_span_ok(text, 1u, 1u)) ra_psx_body_stop(0x800194A4u, text, "r8");
        ch = ra_lbu(text);
    }
}

static int text_body(struct CPUState *cpu, uint32_t text)
{
    const uint32_t sp = SP, rec = sp - 0x18u;
    if (!ra_span_ok(rec, 0x18u, 4u) || !ra_span_ok(text, 1u, 1u)) return 0;          /* the first read faults: decline */
    if (ra_lbu(text) == 0u) { A0 = 0u; return 1; }    /* the original leaves $a0 = the byte */
    ra_sw(rec + 4u, RA);
    SP = rec;
    text_loop(cpu, rec, text);
    A0 = 0u;
    SP = sp;
    return 1;
}

static int text_resume_body(struct CPUState *cpu, uint32_t rec)
{
    text_loop(cpu, rec, ra_lw(rec + 8u));
    A0 = 0u;
    SP = rec + 0x18u;
    RA = ra_lw(rec + 4u);
    return 1;
}

static int text_resume(struct CPUState *cpu, uint32_t rec)
{
    return run_forceable(cpu, text_resume_body, rec);
}

int ra_resume_main_text(struct CPUState *cpu)
{
    return run_forceable(cpu, text_body, A0);
}

/* ---------------------------------------------------------------------------
 * main 0x800194C8  text at  (decomp/src_nonmatching/models/main_800194C8.c)
 *
 * void func_800194C8_guest(int x, int y, psx_u32 s): func_80019020(x, y)
 * (jal 0x800194D4, return 0x800194DC; a leaf storing the position), then
 * func_8001947C(s) (jal 0x800194DC, return 0x800194E4), which can switch
 * threads (above; its stores stay in its own 0x18 frame). Frame 0x18. The
 * second call is the last thing the body does: nothing is live after it.
 * $v0: 0x8001947C's.
 */
static RaRSite s_site_text_at = {
    "ResumeTextAt@800194E4", 0x800194E4u, 0x8001947Cu, 0x800194C8u, 0x18u,
    { 0x8FBF0014u, 0x8FB00010u }, NULL, 0, 0, 0, 0, 0 };

static int text_at_body(struct CPUState *cpu, uint32_t unused)
{
    (void)unused;
    const uint32_t sp = SP, rec = sp - 0x18u, s = cpu->gpr[6];
    if (!ra_span_ok(rec, 0x18u, 4u)) return 0;
    ra_sw(rec + 4u, RA);
    SP = rec;
    ra_call(cpu, 0x80019020u, 0x800194DCu);      /* $a0, $a1: the entry's x, y */
    A0 = s;
    rcall(cpu, &s_site_text_at, rec, NULL, 0u);
    SP = sp;
    return 1;
}

static int text_at_resume_body(struct CPUState *cpu, uint32_t rec)
{
    SP = rec + 0x18u;
    RA = ra_lw(rec + 4u);
    return 1;
}

static int text_at_resume(struct CPUState *cpu, uint32_t rec)
{
    return run_forceable(cpu, text_at_resume_body, rec);
}

int ra_resume_main_text_at(struct CPUState *cpu)
{
    return run_forceable(cpu, text_at_body, 0u);
}

/* ---------------------------------------------------------------------------
 * main 0x8001FE40  voice release  (decomp/src_nonmatching/main/main_8001FE40.c)
 *
 * void func_8001FE40(void): voice = D_80054878 (short); when the voice flag
 * D_80093C18[voice] is 1: func_80025200() (jal 0x8001FE64, return
 * 0x8001FE6C), func_800407AC(voice re-read) (jal 0x8001FE70, return
 * 0x8001FE78, a short result), and unless it is -1 the flag of the voice
 * read a third time is cleared; then func_80025248() (jal 0x8001FE9C,
 * return 0x8001FEA4), the unlock helper, which can switch threads
 * (0x8002536C; its stores stay in its own 0x18 frame) and is the last thing
 * the body does. Otherwise the first voice's flag is cleared. Frame 0x18
 * (calls only on the first path). $v0: 0x80025248's, or 1 without calls.
 * Every flag address is in main BSS for any short voice (the decomp's
 * header), so nothing can fault.
 */
#define VOICE 0x80054878u
#define VOICE_FLAGS 0x80093C18u

static RaRSite s_site_voice = {
    "ResumeVoice@8001FEA4", 0x8001FEA4u, 0x80025248u, 0x8001FE40u, 0x18u,
    { 0x08007FAEu, 0x00000000u }, NULL, 0, 0, 0, 0, 0 };

static int voice_body(struct CPUState *cpu, uint32_t unused)
{
    (void)unused;
    const uint32_t sp = SP, rec = sp - 0x18u;
    if (!ra_span_ok(rec, 0x18u, 4u)) return 0;
    int32_t voice = ra_lh(VOICE);
    A0 = (uint32_t)voice;
    const int32_t flag = ra_lb(VOICE_FLAGS + (uint32_t)voice);
    V0 = 1u;
    V1 = (uint32_t)flag;
    if (flag != 1) {
        cpu->gpr[1] = 0x80090000u + (uint32_t)voice;
        ra_sb(VOICE_FLAGS + (uint32_t)voice, 0u);
        return 1;
    }
    cpu->gpr[1] = 0x80090000u + (uint32_t)voice;
    ra_sw(rec + 4u, RA);
    SP = rec;
    ra_call(cpu, 0x80025200u, 0x8001FE6Cu);
    A0 = (uint32_t)ra_lh(VOICE);
    const int32_t r = (int16_t)ra_call(cpu, 0x800407ACu, 0x8001FE78u);
    V0 = (uint32_t)r;
    V1 = 0xFFFFFFFFu;
    if (r != -1) {
        voice = ra_lh(VOICE);
        V0 = (uint32_t)voice;
        cpu->gpr[1] = 0x80090000u + (uint32_t)voice;
        ra_sb(VOICE_FLAGS + (uint32_t)voice, 0u);
    }
    rcall(cpu, &s_site_voice, rec, NULL, 0u);
    SP = sp;
    return 1;
}

static int voice_resume_body(struct CPUState *cpu, uint32_t rec)
{
    SP = rec + 0x18u;
    RA = ra_lw(rec + 4u);
    return 1;
}

static int voice_resume(struct CPUState *cpu, uint32_t rec)
{
    return run_forceable(cpu, voice_resume_body, rec);
}

int ra_resume_main_voice(struct CPUState *cpu)
{
    return run_forceable(cpu, voice_body, 0u);
}

/* ---------------------------------------------------------------------------
 * Resume overrides.
 */
static RaRSite *const s_sites[] = { &s_site_text, &s_site_text_at, &s_site_voice };
#define N_SITES (sizeof s_sites / sizeof s_sites[0])

static int site_override(RaRSite *s, struct CPUState *cpu)
{
    const uint32_t rec = SP;
    if (!ra_span_ok(rec, s->frame, 4u) || ra_lw(rec) != tag_of(rec, s->ra)) {
        s->declined++;            /* the original's own code returning here */
        return 0;
    }
    ra_sw(rec, 0u);
    if (rec == s_forced_rec) {
        s->resumed_forced++;
        s_forced_rec = 0u;
    } else {
        s->resumed++;
        ra_log("resume: %s: a thread switch dropped the port's frame; continuing after the call "
               "($sp 0x%08X)", s->id, (unsigned)rec);
    }
    return s->resume(cpu, rec);
}

static int ov_text(struct CPUState *cpu) { return site_override(&s_site_text, cpu); }
static int ov_text_at(struct CPUState *cpu) { return site_override(&s_site_text_at, cpu); }
static int ov_voice(struct CPUState *cpu) { return site_override(&s_site_voice, cpu); }

void ra_resume_register(int (*is_port)(uint32_t addr))
{
    static FuncOverrideFn const fns[] = { ov_text, ov_text_at, ov_voice };
    s_site_text.resume = text_resume;
    s_site_text_at.resume = text_at_resume;
    s_site_voice.resume = voice_resume;
    const char *f = getenv("RA_RESUME_FORCE");
    s_force_every = f ? (unsigned)strtoul(f, NULL, 0) : 0u;
    int n = 0;
    for (size_t i = 0; i < N_SITES; i++) {
        RaRSite *s = s_sites[i];
        if (!is_port(s->port)) continue;
        if (func_override_add_guarded(s->id, s->ra, fns[i], s->guard, 2, 0) == FO_OK) n++;
        else ra_log("resume: %s not registered", s->id);
    }
    if (n)
        ra_log("resume: %d resume sites registered%s", n,
               s_force_every ? " (RA_RESUME_FORCE: forced resumes)" : "");
}

void ra_resume_write_report(FILE *f)
{
    fprintf(f, " \"resume_force\": %u,\n \"resume_sites\": [\n", s_force_every);
    for (size_t i = 0; i < N_SITES; i++) {
        const RaRSite *s = s_sites[i];
        fprintf(f, "  {\"site\": \"%s\", \"calls\": %" PRIu64 ", \"forced\": %" PRIu64
                ", \"resumed_forced\": %" PRIu64 ", \"resumed\": %" PRIu64 ", \"declined\": %" PRIu64 "}%s\n",
                s->id, s->calls, s->forced, s->resumed_forced, s->resumed, s->declined,
                i + 1 < N_SITES ? "," : "");
    }
    fprintf(f, " ],\n");
}
