/* ra_state.h - Red Asphalt race state map (RA30), for native code and tools.
 *
 * Guest addresses and field offsets settled from two sources: the matching
 * decomp's headers (carelem.h, camrec.h, race.h, race_800675BC.c,
 * race_8006B094.c) and live runs under the debug server (read, drive,
 * write and watch the HUD). Every entry names its evidence in
 * documentation/06-game-state-map.md; "decomp" alone means not yet checked
 * live. Main-EXE addresses are fixed; RACE addresses are valid only while
 * the RACE overlay is resident (check before reading, as presentation.c does).
 */
#ifndef RA_STATE_H
#define RA_STATE_H

/* ---- Game flow (main small data, whole session) ------------------------ */
#define RA_PHASE             0x800543A0u /* int: 0 boot, 1 title, 3 world menu, 11 race, 13 results */
#define RA_PHASE_RACE        11u
#define RA_PHASE_RESULTS     13u
#define RA_PHASE_DEMO        8u  /* OPTIONS > DEMO race; 5 = OPTIONS after it */
#define RA_PHASE_TITLE       1u
#define RA_PHASE_WORLD       3u
#define RA_PHASE_CARD_SCREEN 4u  /* title LOAD GAME: memory card screen, then the world menu */
#define RA_PHASE_ATTRACT     9u  /* title idle: intro movies, then an attract demo race */
#define RA_PHASE_TRIAL       10u
#define RA_PHASE_TOTAL_CHAOS 7u  /* hidden quick-race screen (title code L2 + R2), RA35 */
#define RA_PHASE_TC_RACE     12u /* TOTAL CHAOS race */
#define RA_PHASE_TC_RESULTS  14u /* its results, then back to 7 */
#define RA_PHASE_ENDING      15u /* ending movies and credits, then 0 */
#define RA_PHASE_GAME_OVER   16u /* game over (or an ending with the cheat flag), then 0 */
#define RA_PHASE_CONTROLLER  17u /* CONTROLLER CONFIG */

/* ---- Demo playback (RACE; files SPLASH/DEMO0..2.SCR) --------------------- */
#define RA_DEMO_ACTIVE       0x80054E22u /* u8: 1 while a demo plays */
#define RA_DEMO_FRAME_COUNTS 0x800566F0u /* s8 *: entries per frame */
#define RA_DEMO_FRAME_INDEX  0x800566C8u /* s16 */
#define RA_DEMO_FRAME_TOTAL  0x800566ACu /* s16 */
#define RA_DEMO_ENTRIES      0x800566B4u /* 8-byte pad entries */
#define RA_DEMO_ENTRY_INDEX  0x800566F8u /* s16 */
#define RA_DEMO_ENTRY_TOTAL  0x800566A4u /* s16 */
#define RA_SIM_STEPS         0x800549ECu /* int: pad entries / simulation steps this frame */

/* ---- The game's own file table (main data; FileFind 0x80023EE0) --------- */
#define RA_FILE_TABLE        0x80049260u /* {char name[16]; u32 lba; u32 size;}, 0x18 bytes each */
#define RA_FILE_DIR_FIRST    0x80049218u /* s16[34]: first file index per directory */
#define RA_RACE_STATE        0x800543A4u /* int: 6 loading, 0 flyover, 1 racing, 2 paused, 3 restarting, 4 time out, 5 finish, 8 over */
#define RA_RACE_STATE_PAUSED 2u
#define RA_RACE_STATE_RESTART 3u
#define RA_VOLUME_EFFECTS    0x80054398u /* u16: 0..127 */
#define RA_VOLUME_MUSIC      0x8005439Au /* u16: 0..127 */
#define RA_MUSIC_SELECTION   0x800543A9u /* u8: 0 random, 1..9 = CD track 2..10 */
#define RA_MUSIC_COUNT       0x800543AAu /* s8: songs on the disc (9) */
#define RA_MUSIC_RANDOM      0x80054858u /* u8: random mode */
#define RA_MUSIC_STARTED     0x8005485Cu /* u8: music started (Music_Resume plays) */

/* ---- Overlay memory (OverlayLoad 0x8001F8AC: X.SDA + X.BIN pair) --------- */
#define RA_OVL_SDA           0x80054AA8u /* overlay small data ($gp variables) */
#define RA_OVL_BSS           0x8005626Cu /* overlay BSS, cleared at each overlay load */
#define RA_OVL_BIN           0x8005DE90u /* overlay code and data */

/* ---- Race pause menu (RACE overlay BSS) ---------------------------------- */
#define RA_PAUSE_MENU_STATE  0x80056494u /* int: 7 list, 2 volume, 5 tunes, 12 quit?, 1 restart chosen */
#define RA_PAUSE_CURSOR      0x80056498u /* int: 0 CONTINUE 1 RESTART 2 VOLUME 3 RADAR 4 INDICATORS 5 TUNE 6 QUIT */

/* ---- Race globals (RACE overlay unless noted) --------------------------- */
#define RA_LAP_SECONDS       0x80054D18u /* s8: latch of the lap clock's seconds (the lap time limit ticks when it changes) */
#define RA_LAP_TIME_LEFT     0x80056404u /* s16: HUD skull counter: seconds left in this lap; refilled at the line, at 0 time out */
#define RA_LAP_LIMIT_MIN     0x80056400u /* u8: this track's lap time limit, minutes (+1: seconds; L.A. 1: 2:00) */
#define RA_LAP_CLOCK         0x80056444u /* u8[4]: +1 minutes, +2 seconds, +3 frames 0..59; cleared at the line */
#define RA_LAP_TARGET_MIN    0x8005640Cu /* u8: target lap (HUD LAP BONUS) minutes, +1 seconds; a lap at or under it is a record */
#define RA_RECORD_LAPS       0x80098E14u /* s16: record laps this race (LAP BONUS = count x world rate) */
#define RA_HUD_CAR           0x80056520u /* struct CarElem *: the car the HUD shows (player 1) */
#define RA_CAR_ELEMS         0x8005D9A0u /* struct CarElem[7], stride 0x38 (RACE overlay BSS) */
#define RA_CAR_ELEM_SIZE     0x38u
#define RA_CAR_TABLE         0x8005DB28u /* struct CarElem *[7]; null = empty slot */
#define RA_CAR_SLOTS         7
#define RA_CAMERA            0x800999F0u /* struct CamRec, 0x1C0 bytes (main BSS, persistent) */
#define RA_CAM_DISTANCE_VAR  0x80054BB4u /* int: chase distance, 399 near / 720 far (RACE) */
#define RA_CAM_HEIGHT_VAR    0x80054BACu /* int: chase height, 130 near / 180 far (RACE) */
#define RA_BUTTON_MAPS       0x80048E10u /* 11 control presets x 9 u16 masks (18 bytes) */

/* ---- Car element (CarElem, 0x38 bytes) --------------------------------- */
#define RA_ELEM_ID           0x00u /* int: slot index */
#define RA_ELEM_CONTROL      0x04u /* void *: human cars only; byte +0 = control preset */
#define RA_ELEM_AI           0x08u /* void *: AI cars only */
#define RA_ELEM_HUD          0x0Cu /* void *: HUD record (human cars only) */
#define RA_ELEM_DIST         0x10u /* int[7]: pairwise distance to car i, -1 = not tracked */
#define RA_ELEM_BODY         0x34u /* void *: the car body (below) */

/* ---- Car body (elem +0x34, about 0x6F0 bytes, heap) --------------------- */
#define RA_BODY_FLAGS        0x000u /* u32: state and input flags below */
#define RA_BODYF_WRECKED     0x00000002u /* armour reached 0; cleared at the respawn */
#define RA_BODYF_FIRE1       0x00000008u /* fire weapon 1 this frame */
#define RA_BODYF_FIRE2       0x00000010u /* fire weapon 2 this frame */
#define RA_BODYF_GHOST       0x00000080u /* 210 race frames (7 s) after a respawn or pickup: translucent, no hits, no lock-on */
#define RA_BODYF_SHIELD      0x00000100u /* shield pickup, 210 race frames: no hits */
#define RA_BODYF_RESPAWNING  0x00000400u /* set while a wreck respawns; ends pickup timers */
#define RA_BODYF_DRAIN       0x00002000u /* armour -1 per frame (hit by weapon kinds 14 / 19) */
#define RA_BODYF_FINISHED    0x00010000u /* laps to go reached 0: no hits, no damage, auto-brake */
#define RA_BODYF_NITRO       0x00100000u /* nitro this frame */
#define RA_BODY_ARMOUR       0x008u /* s16: armour now (HUD ARMOR bars) */
#define RA_BODY_ARMOUR_MAX   0x00Au /* s16: armour maximum (320 on the test car) */
#define RA_BODY_NITRO        0x00Cu /* s16: nitro charges (HUD NITRO) */
#define RA_BODY_WRECK_TIMER  0x00Eu /* s16: 60 at a wreck, 30 after the respawn, counts down */
#define RA_BODY_RANK         0x01Cu /* u8: race position, 1 = leader (HUD RANK) */
#define RA_BODY_LAPS_TO_GO   0x01Du /* u8: decrements at each start-line crossing */
#define RA_BODY_TO_LINE      0x022u /* s16: segments left to the start line in this lap */
#define RA_BODY_TO_FINISH    0x024u /* s16: segments left to the finish; ranks sort by it */
#define RA_BODY_WEAPON1      0x028u /* RaceWeapon *: first weapon slot */
#define RA_BODY_WEAPON2      0x02Cu /* RaceWeapon *: second weapon slot */
#define RA_BODY_HIT_KIND     0x030u /* s8: pending hit's weapon kind, -1 none */
#define RA_BODY_HIT_ATTACKER 0x031u /* s8: attacker's car slot of the last hit */
#define RA_BODY_LAST_KIND    0x033u /* s8: weapon kind of the last hit */
#define RA_BODY_HIT_DAMAGE   0x034u /* s16: pending damage */
#define RA_BODY_UPGRADES     0x010u /* u16: armour | engine << 2 | tires << 4 upgrade levels (low bits) */
#define RA_BODY_LOCK_ON      0x038u /* u8: weapon 1 locks on (kind table +0x06: kinds 0, 3, 7) */
#define RA_BODY_LOCK_STATE   0x03Cu /* int: 0 search, 1 / 2 acquiring, 3 locked */
#define RA_BODY_TARGET       0x040u /* s8: lock-on target slot (L1 picks the next), -1 none */
#define RA_BODY_BACKWARDS    0x45Cu /* u32: 0x10 = the car faces backwards along the track (player 1 only) */
#define RA_BODY_DRIVE        0x360u /* CarDrive block (race.h) */
#define RA_BODY_SPEED        0x466u /* s16: speed; HUD shows speed * 360000 / 369600; about 2/3 of road speed */
#define RA_BODY_ROAD_SPEED   0x468u /* s16: road speed = revs x gear ratio, capped by RA_BODY_ENGINE_MAX */
#define RA_BODY_POS          0x47Cu /* int[3]: world position x, y, z */
#define RA_BODY_POS_PREV     0x48Cu /* int[3]: position copy (decomp: motion) */
#define RA_BODY_FORWARD      0x4B4u /* int[3]: forward unit vector (4096 = 1.0) */
#define RA_BODY_SIDE         0x4D4u /* int[3]: side unit vector */
#define RA_BODY_ENGINE_MAX   0x506u /* s16: revs and road speed cap (250 on the test car) */
#define RA_BODY_REVS         0x508u /* s16: engine revs (decomp: boost); recomputed at each gear change */
#define RA_BODY_STEER_LIMIT  0x51Au /* s16: steering limit (L2 / R2 with a direction widen it by 14) */
#define RA_BODY_STEER        0x51Cu /* s16: steering now */
#define RA_BODY_GEAR         0x50Au /* u8: gear, 0 .. 4 */

/* ---- Computer-driven cars (RA34; RACE) ------------------------------------ */
#define RA_ELEM_SKILLS       0x2Du /* u8[4] in the car element: Driving, Aggression, Tactical, prediction level */
#define RA_ELEM_AI           0x08u /* AI record * (0xA4 bytes, AI cars only) */
#define RA_AI_FLAGS          0x40u /* u8: 0x80 may re-pick the lane, 0x20 may slide, 0x10 follow point, 0x04 on line */
#define RA_AI_RANGE_SQ       0x48u /* int: squared weapon range (+0x4C: a third, rear weapon) */
#define RA_AI_LANE           0x50u /* s8: lane 0..3, left to right */
#define RA_AI_PACE_MODE      0x64u /* int: 1 rival (slot 2), 0 rabbit (3, 4), 3 pack (5, 6) */
#define RA_AI_STEER_ERROR    0x68u /* int: side vector . direction to the target point */
#define RA_AI_PACE           0x6Cu /* s16[5]: speed caps for catch-up bands 0 (far ahead) .. 4 (far behind) */
#define RA_AI_LOOKAHEAD      0x80u /* s8: segments ahead to aim at (4, shorter after contact) */
#define RA_AI_EVENT          0x95u /* s8: current manoeuvre, -1 none */
#define RA_AI_FIRE_BONUS     0x98u /* s16: 105 x (Aggression - Tactical), added to the fire chance */
#define RA_AI_BASE_SPEED     0x800564E4u /* s16: player cap - engine level - 1 + difficulty, clamped */
#define RA_AI_BAND_LIMITS    0x800564F0u /* int[4]: segment gaps 5, 1, -1, -5 that split the five bands */

/* ---- Live weapon record (RaceWeapon, 0x80 bytes, 15 at RACE 0x80059808) - */
#define RA_WEAPONS           0x80059808u
#define RA_WEAPON_TYPE       0x00u /* int: weapon kind, row of D_80087870[20] */
#define RA_WEAPON_DAMAGE     0x08u /* u16: damage per hit (x1.5 when +0x12 is set) */
#define RA_WEAPON_DELAY      0x0Au /* s16: race frames between shots (decomp: ammo); kind row x Tactical factor */
#define RA_WEAPON_CHARGE     0x13u /* s8: 0 .. 100; drops by the cost when fired, recharges */
#define RA_WEAPON_COST       0x14u /* s8: charge per use (Fazer 5, Optical 100) */
#define RA_WEAPON_TIMER      0x16u /* s16: set to the delay at a shot, counts down; fires again below 1 */
#define RA_WEAPON_OWNER      0x20u /* s8: owner's car slot */

/* ---- Kills and deaths (main BSS) ---------------------------------------- */
#define RA_KILLS_P1          0x80098E18u /* s16: wrecks credited to player 1 (HUD KILLS) */
#define RA_KILLS_P2          0x80098E1Au /* s16: wrecks credited to player 2 */
#define RA_DEATHS_P1         0x80098E1Cu /* s16: player 1's wrecks */
#define RA_SLOT_P1           0x80054AA0u /* int: player 1's car slot (0) */
#define RA_SLOT_P2           0x800549E8u /* int: player 2's car slot (1) */

/* ---- Track data (RACE) -------------------------------------------------- */
#define RA_TRACK_HEAD        0x800566A0u /* TrackHead *: 0x188-byte header of the track pack */
#define RA_TRACK_SEGS        0x800566F4u /* TrackSeg *: segment table, 0x3C bytes each */
#define RA_TRACK_LINKS       0x800565FCu /* s16 pairs: junctions (pit lane in / out) */
#define RA_HEAD_SEG_COUNT    0x12u /* u16 */
#define RA_HEAD_COLOURS      0x20u /* RGBx table */
#define RA_HEAD_FOG          0x80u /* {u16 colour index, u16 fog distance}[k] */
#define RA_SEG_SIZE          0x3Cu
#define RA_SEG_KIND          0x00u /* u8: 0 road, 64 corner, 8 pit lane, 1 end */
#define RA_SEG_NEXT          0x04u /* s16 */
#define RA_SEG_PREV          0x06u /* s16 */
#define RA_SEG_TO_LINE       0x08u /* u16: segments to the start line */
#define RA_SEG_LEFT          0x0Cu /* int[3]: left edge point */
#define RA_SEG_RIGHT         0x1Cu /* int[3]: right edge point */
#define RA_SEG_FLAGS         0x02u /* u16: bits below (Race_TrackSegFlags) */
#define RA_SEGF_WALL_LEFT    0x0001u /* left edge closed; clear where the pit lane joins */
#define RA_SEGF_WALL_RIGHT   0x0002u /* right edge closed */
#define RA_SEGF_SKY          0x0004u /* draw the sky backdrop */
#define RA_SEGF_SKY_ALT      0x0008u /* the same when the HUD car body +0x45C has 0x10 */
#define RA_SEGF_FOG_SHIFT    4u      /* 2 bits: 0 / 3 no fog, 1 fog entry 0, 2 cycling entries */
#define RA_SEGF_FOG_BACK_SHIFT 6u    /* 2 bits: the same when the camera faces back (view 3) */
#define RA_SEGF_REVERB_SHIFT 8u      /* 3 bits: reverb mode for ReverbModeSet (0 off) */
#define RA_SEGF_REVERB_BACK_SHIFT 11u /* 3 bits: the same when the camera faces back */
#define RA_SEGF_LINK_LEFT    0x4000u /* respawn walk (Race_CarReset) may take the left junction past a wall */
#define RA_SEGF_LINK_RIGHT   0x8000u /* the same on the right */
#define RA_CAM_SEG_DRAWN     0x800565C0u /* int: segment Race_RenderFrame last drew from */
#define RA_REVERB_MODE       0x800547BCu /* u32: mode last set by ReverbModeSet (main) */
#define RA_FOG_NOW           0x80054840u /* u16: fog distance in use (main; rewritten every frame) */

/* ---- Camera record (CamRec) --------------------------------------------- */
#define RA_CAM_VIEW          0x000u /* u8: 1 near chase, 2 far chase, 0 bumper; Select cycles 1 -> 0 -> 2 */
#define RA_CAM_CAR           0x158u /* void *: followed car body; writing it moves the view */
#define RA_CAM_PROJECTION    0x196u /* s16: GTE screen distance (field of view): 250 chase, 325 bumper */
#define RA_CAM_PROJECTION_REST 0x198u /* s16: its resting value (nitro zoom eases away and back) */
#define RA_CAM_FROM          0x19Cu /* int[3]: eye */
#define RA_CAM_TO            0x1A8u /* int[3]: look-at point */
#define RA_CAM_ROLL          0x1B4u /* int: roll (GsRVIEW2 rz) */

/* ---- Career profile (game record, main BSS) ------------------------------ */
#define RA_GAME_RECORD       0x80099948u /* 0x98 bytes: header + two 0x40-byte profiles */
#define RA_REC_WORLD         0x00u /* int: world, 0 Los Angeles 1 Hell 2 Neo 3 Cloud 4 Arena */
#define RA_REC_TRACK         0x04u /* s16: track in the world, 0..5 (T1..T6); next one after a race */
#define RA_REC_PROFILE_P1    0x0Cu /* profile of player 1 (MENUS pointer 0x80054B2C) */
#define RA_REC_PROFILE_P2    0x4Cu /* profile of player 2, same layout */
#define RA_REC_TWO_PLAYER    0x06u /* u8: link-cable two-player race */
#define RA_REC_COOP          0x07u /* u8: two-player cooperative (else versus) */
#define RA_REC_DIFFICULTY    0x8Cu /* u8: 0 Sissy Boy, 1 Veteran, 2 Death Wish */
#define RA_REC_FAILS         0x8Du /* u8: failed attempts at a world's last track; the third is game over */
#define RA_REC_CHEATED       0x95u /* u8: cheat flag; an ending becomes game over */
#define RA_REC_RACE_SEED     0x90u /* int: random seed for the next race (menu frame counter at RACE) */
#define RA_PROF_CASH_K       0x00u /* u16: cash in thousands (150 at the start) */
#define RA_PROF_EXP          0x02u /* u16: experience points (5 at the start) */
#define RA_PROF_DRIVING      0x04u /* u8: Driving level 0..8 (screen shows +1) */
#define RA_PROF_AGGRESSION   0x05u /* u8: Aggression level 0..8 */
#define RA_PROF_TACTICAL     0x06u /* u8: Tactical level 0..8 */
#define RA_PROF_POINTS       0x08u /* int: chaos points */
#define RA_PROF_POINTS2      0x0Cu /* u32: chaos points, second copy */
#define RA_PROF_CAR_SEL      0x10u /* u8: selected car (decomp) */
#define RA_PROF_INDICATORS   0x12u /* u8: pause menu INDICATORS option (1 default) */
#define RA_PROF_RADAR_ALL    0x13u /* u8: pause menu RADAR option: radar shows every car (checked live) */
#define RA_PROF_DRIVER       0x18u /* int: driver, -1 none (0 Handsome Jack Bloodwheel) */
#define RA_PROF_CAR_OWNED    0x20u /* int: owned car, -1 none (0 BOMBACK) */
#define RA_PROF_UPGRADES     0x24u /* int[6]: car upgrade levels 0..3: armor, engine, tires, weapon 1, weapon 2, (nitro row, unused) */
#define RA_PROF_NITROS       0x3Cu /* int: nitro count (4 at the start, max 10); a race spends it */

/* ---- Results screen (MENUS phase; RACE pointers live here during a race) -- */
#define RA_RES_CASH_PRIZE_K  0x80056288u /* int: CASH PRIZE shown, thousands */
#define RA_RES_CASH_BONUS_K  0x8005628Cu /* int: CASH BONUS shown, thousands */
#define RA_RES_LAP_BONUS_K   0x80056290u /* int: LAP BONUS shown, thousands */
#define RA_RES_KILLS_SHOWN   0x80056298u /* int: KILLS shown (counts up to RA_KILLS_P1) */
#define RA_RES_DEATHS_SHOWN  0x8005629Cu /* int: DEATHS shown (counts up to RA_DEATHS_P1) */
#define RA_RES_EXP_EARNED    0x800562A0u /* int: EXP. POINTS earned */
#define RA_RES_POINTS_NEEDED 0x800562A4u /* int: POINTS NEEDED TO ADVANCE */
#define RA_STAT_PRICES       0x80076F84u /* MENUS int[8]: EXP price of the next level */

#endif
