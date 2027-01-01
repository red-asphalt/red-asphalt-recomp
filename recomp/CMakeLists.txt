cmake_minimum_required(VERSION 3.20)
# Red Asphalt (USA, SLUS-00282) - native recompilation on PSXRecomp.
#
# Layout: this directory is the title project root. psxrecomp/ and recomp-ui/
# are pinned submodules. generated/ is produced locally from the player's own
# disc by tools/local/build.py and is never committed. Title code lives in
# src/ra/ (see documentation/01-architecture-and-roadmap.md).
set(PSXRECOMP_ROOT "${CMAKE_CURRENT_SOURCE_DIR}/psxrecomp" CACHE PATH
    "Path to psxrecomp")
if(NOT EXISTS "${PSXRECOMP_ROOT}/runtime/runtime.cmake")
    message(FATAL_ERROR
        "PSXRecomp runtime is missing: ${PSXRECOMP_ROOT}/runtime/runtime.cmake\n"
        "Run: git submodule update --init --recursive")
endif()

project(red_asphalt_recomp LANGUAGES C CXX)

# Optimize the generated instruction helpers for throughput while keeping
# debug info (GNU/Clang only; MSVC keeps its defaults).
foreach(_ra_lang C CXX)
    if(CMAKE_${_ra_lang}_COMPILER_ID MATCHES "GNU|Clang" AND NOT MSVC)
        string(REGEX REPLACE "(^| )-O2( |$)" "\\1-O3\\2"
            CMAKE_${_ra_lang}_FLAGS_RELWITHDEBINFO "${CMAKE_${_ra_lang}_FLAGS_RELWITHDEBINFO}")
    endif()
endforeach()

include("${PSXRECOMP_ROOT}/runtime/runtime.cmake")

# Title mod catalog (Modernized profile packages). The framework stages it,
# with its builtin psx.* packages, into <exe-dir>/mods/bundled.
set(RA_PRELOADED_MODS "${CMAKE_CURRENT_SOURCE_DIR}/mods/preloaded")
if(NOT IS_DIRECTORY "${RA_PRELOADED_MODS}")
    set(RA_PRELOADED_MODS "NONE")
endif()

set(RA_DECOMP_ROOT "$ENV{RA_DECOMP_ROOT}" CACHE PATH "Red Asphalt matching-decomp checkout")
if(NOT RA_DECOMP_ROOT)
    set(RA_DECOMP_ROOT "D:/Projects/RED-ASPHALT-PSX-decomp")
endif()

# Title sources compiled into the runtime (native replacements, the
# differential checker, enhancements). Keep this list explicit.
set(RA_TITLE_SOURCES
    "${CMAKE_CURRENT_SOURCE_DIR}/src/ra/ra_main.c"
    "${CMAKE_CURRENT_SOURCE_DIR}/src/ra/native_registry.c"
    "${CMAKE_CURRENT_SOURCE_DIR}/src/ra/diffcheck.c"
    "${CMAKE_CURRENT_SOURCE_DIR}/src/ra/callrec.c"
    "${CMAKE_CURRENT_SOURCE_DIR}/src/ra/guest_returns.c"
    "${CMAKE_CURRENT_SOURCE_DIR}/src/ra/guest_mem.c"
    "${CMAKE_CURRENT_SOURCE_DIR}/src/ra/presentation.c"
    "${CMAKE_CURRENT_SOURCE_DIR}/src/ra/camera.c"
    "${CMAKE_CURRENT_SOURCE_DIR}/src/ra/loading.c"
    "${CMAKE_CURRENT_SOURCE_DIR}/src/ra/demo.c"
    "${CMAKE_CURRENT_SOURCE_DIR}/src/ra/restart.c"
    "${CMAKE_CURRENT_SOURCE_DIR}/src/ra/cardisplay.c"
    "${CMAKE_CURRENT_SOURCE_DIR}/src/ra/input.c"
    "${CMAKE_CURRENT_SOURCE_DIR}/src/ra/drawdist.c"
    "${CMAKE_CURRENT_SOURCE_DIR}/src/ra/catchup.c"
    "${CMAKE_CURRENT_SOURCE_DIR}/src/ra/coverage.c"
    "${CMAKE_CURRENT_SOURCE_DIR}/src/ra/native/main_geometry.c"
    "${CMAKE_CURRENT_SOURCE_DIR}/src/ra/native/race_physics.c"
    "${CMAKE_CURRENT_SOURCE_DIR}/src/ra/native/race_calls.c"
)
# Native ports reproduce MIPS two's-complement arithmetic; never let the host
# compiler treat signed overflow as undefined in title code.
set_source_files_properties(${RA_TITLE_SOURCES} PROPERTIES COMPILE_OPTIONS "$<$<NOT:$<C_COMPILER_ID:MSVC>>:-fwrapv>")

# RA13: the decomp's NON_MATCHING bodies compiled in place, unchanged, from
# the checkout (nothing is copied here). They reach memory only through the
# port-only psx_mem.h API, which guest_mem.c implements. Opt-in ports
# (native/decomp_bodies.c, the RA_DECOMP_BODIES block of ports.def).
set(RA_DECOMP_BODY_SRCS
    "${RA_DECOMP_ROOT}/decomp/src_nonmatching/models/main_800288F0.c"
    "${RA_DECOMP_ROOT}/decomp/src_nonmatching/models/main_80028A08.c"
    "${RA_DECOMP_ROOT}/decomp/src_nonmatching/models/main_80028AB0.c"
    "${RA_DECOMP_ROOT}/decomp/src_nonmatching/models/main_80039FE0.c")
set(RA_DECOMP_BODIES OFF)
if(EXISTS "${RA_DECOMP_ROOT}/decomp/include_port/psx_mem.h")
    set(RA_DECOMP_BODIES ON)
    foreach(_ra_b ${RA_DECOMP_BODY_SRCS})
        if(NOT EXISTS "${_ra_b}")
            set(RA_DECOMP_BODIES OFF)
        endif()
    endforeach()
endif()
if(RA_DECOMP_BODIES)
    set_source_files_properties(${RA_DECOMP_BODY_SRCS} PROPERTIES
        COMPILE_DEFINITIONS "NON_MATCHING;PSX_MEM_PORT"
        INCLUDE_DIRECTORIES "${RA_DECOMP_ROOT}/decomp/include_port"
        COMPILE_OPTIONS "$<$<NOT:$<C_COMPILER_ID:MSVC>>:-fwrapv>")
    set(_ra_dbody_wrapper "${CMAKE_CURRENT_SOURCE_DIR}/src/ra/native/decomp_bodies.c")
    set_source_files_properties("${_ra_dbody_wrapper}" PROPERTIES
        COMPILE_OPTIONS "$<$<NOT:$<C_COMPILER_ID:MSVC>>:-fwrapv>")
    # RA38: bodies wired by tools/local/thunk_gen.py (decomp_calls.toml). The
    # generated list renames each body and its callees (the plain names are
    # the generated main functions) to the thunks in decomp_calls.gen.c. They
    # include the decomp's headers. A body missing from the checkout leaves
    # them all out.
    set(RA_DECOMP_LEAF_SRCS ${RA_DECOMP_BODY_SRCS})
    # RA43 / RA48: resumable and tagged bodies are compiled from a copy that
    # `thunk_gen.py transform` writes here at build time (decomp code, never
    # committed): resume points after their calls that can switch threads,
    # and a name per C call where the site graph alone cannot tell the site.
    set(RA_RESUME_DIR "${CMAKE_CURRENT_BINARY_DIR}/ra_resume")
    set(RA_MATCHED_DIR "${CMAKE_CURRENT_BINARY_DIR}/ra_matched")
    include("${CMAKE_CURRENT_SOURCE_DIR}/src/ra/native/decomp_calls.gen.cmake")
    set(_ra_dcalls_ok ON)
    foreach(_ra_b ${RA_DECOMP_CALL_SRCS})
        string(FIND "${_ra_b}" "${RA_RESUME_DIR}/" _ra_gen)
        if(_ra_gen EQUAL 0)
            continue()
        endif()
        if(NOT EXISTS "${_ra_b}")
            set(_ra_dcalls_ok OFF)
            message(STATUS "red-asphalt: ${_ra_b} not found; thunk_gen bodies left out")
        endif()
    endforeach()
    if(RA_DECOMP_RESUME)
        find_package(Python3 3.11 COMPONENTS Interpreter)
        if(NOT Python3_Interpreter_FOUND)
            set(_ra_dcalls_ok OFF)
            message(STATUS "red-asphalt: no Python 3.11+ for thunk_gen.py transform; thunk_gen bodies left out")
        endif()
    endif()
    # RA87: thunk_gen.py reads the listings of a whole unit (about 20 seconds)
    # for the first body and takes a second or two for each one after it, so a
    # command transforms a group of them: jobs "source|output"
    function(ra_transform_bodies name)
        list(LENGTH ARGN _n)
        set(_at 0)
        while(_at LESS _n)
            list(SUBLIST ARGN ${_at} 48 _group)
            set(_in "")
            set(_out "")
            foreach(_job ${_group})
                string(REPLACE "|" ";" _job "${_job}")
                list(GET _job 0 _src)
                list(GET _job 1 _dst)
                list(APPEND _in "${_src}")
                list(APPEND _out "${_dst}")
            endforeach()
            set(_list "${RA_RESUME_DIR}/${name}_${_at}.txt")
            string(REPLACE ";" "\n" _text "${_group}")
            file(GENERATE OUTPUT "${_list}" CONTENT "${_text}\n")
            add_custom_command(
                OUTPUT ${_out}
                COMMAND ${CMAKE_COMMAND} -E env "RA_DECOMP_ROOT=${RA_DECOMP_ROOT}"
                        "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/tools/local/thunk_gen.py"
                        transform "@${_list}"
                DEPENDS ${_in} "${_list}"
                        "${CMAKE_CURRENT_SOURCE_DIR}/tools/local/thunk_gen.py"
                        "${CMAKE_CURRENT_SOURCE_DIR}/tools/local/resume_xform.py"
                        "${CMAKE_CURRENT_SOURCE_DIR}/tools/local/c_lower.py"
                        "${CMAKE_CURRENT_SOURCE_DIR}/tools/local/c_flow.py"
                        "${CMAKE_CURRENT_SOURCE_DIR}/tools/local/decomp_asm.py"
                COMMENT "thunk_gen.py transform ${name} from ${_at} (RA43 resume points, RA48 call tags)"
                VERBATIM)
            math(EXPR _at "${_at} + 48")
        endwhile()
    endfunction()
    set(_ra_r_jobs "")
    foreach(_ra_r ${RA_DECOMP_RESUME})
        string(REPLACE "|" ";" _ra_r "${_ra_r}")
        list(GET _ra_r 0 _ra_r_file)
        list(GET _ra_r 1 _ra_r_tag)
        set(_ra_r_src "${RA_DECOMP_ROOT}/decomp/src_nonmatching/${_ra_r_file}")
        if(NOT EXISTS "${_ra_r_src}")
            set(_ra_dcalls_ok OFF)
            message(STATUS "red-asphalt: ${_ra_r_src} not found; thunk_gen bodies left out")
            continue()
        endif()
        list(APPEND _ra_r_jobs "${_ra_r_src}|${RA_RESUME_DIR}/${_ra_r_tag}.c")
    endforeach()
    if(_ra_dcalls_ok)
        ra_transform_bodies(bodies ${_ra_r_jobs})
        set_source_files_properties(${RA_DECOMP_CALL_SRCS} PROPERTIES
            INCLUDE_DIRECTORIES "${RA_DECOMP_ROOT}/decomp/include_port;${RA_DECOMP_ROOT}/decomp/include;${RA_DECOMP_ROOT}/decomp/third_party/psyq-4.0/include"
            COMPILE_OPTIONS "$<$<NOT:$<C_COMPILER_ID:MSVC>>:-fwrapv;-funsigned-char;-fcommon;-w>")
        set(_ra_dcalls_gen "${CMAKE_CURRENT_SOURCE_DIR}/src/ra/native/decomp_calls.gen.c")
        set_source_files_properties("${_ra_dcalls_gen}" PROPERTIES
            COMPILE_OPTIONS "$<$<NOT:$<C_COMPILER_ID:MSVC>>:-fwrapv>")
        list(APPEND RA_DECOMP_BODY_SRCS "${_ra_dcalls_gen}" ${RA_DECOMP_CALL_SRCS})
        set(RA_DECOMP_CALLS ON)
    endif()
    # RA79: matched decomp C wired as bodies. tools/local/c_port.py writes
    # each as a modeled-memory body into RA_MATCHED_DIR at configure time
    # (decomp code, never committed; it needs pycparser and the C
    # preprocessor). Any translation that fails leaves only these bodies
    # out (RA_DECOMP_MATCHED guards their ports and thunks).
    set(RA_DECOMP_MATCHED_ON OFF)
    # the changed pins of both checks (the matched one below, RA40's after it)
    set(RA_DECOMP_CHANGED "")
    if(RA_DECOMP_CALLS AND RA_DECOMP_MATCHED)
        set(_ra_m_ok ON)
        if(NOT Python3_Interpreter_FOUND)
            find_package(Python3 3.11 COMPONENTS Interpreter)
        endif()
        if(NOT Python3_Interpreter_FOUND)
            set(_ra_m_ok OFF)
        endif()
        set(_ra_c_port "${CMAKE_CURRENT_SOURCE_DIR}/tools/local/c_port.py")
        set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${_ra_c_port}"
            # RA86: the frame and v0 options of its entries
            "${CMAKE_CURRENT_SOURCE_DIR}/src/ra/native/decomp_calls.toml")
        foreach(_ra_m ${RA_DECOMP_MATCHED})
            set(_ra_m_src "${RA_DECOMP_ROOT}/decomp/src/${_ra_m}")
            if(NOT EXISTS "${_ra_m_src}")     # RA85: a plain C port body
                set(_ra_m_src "${RA_DECOMP_ROOT}/decomp/src_nonmatching/${_ra_m}")
            endif()
            set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${_ra_m_src}")
        endforeach()
        if(_ra_m_ok)
            # RA87: all of them in one run; a file whose text is the same is not
            # written, so what depends on it does not run again
            string(REPLACE ";" "\n" _ra_m_list "${RA_DECOMP_MATCHED}")
            file(WRITE "${RA_MATCHED_DIR}/list.txt" "${_ra_m_list}\n")
            execute_process(
                COMMAND ${CMAKE_COMMAND} -E env "RA_DECOMP_ROOT=${RA_DECOMP_ROOT}" "RA_CPP=${CMAKE_C_COMPILER}"
                        "${Python3_EXECUTABLE}" "${_ra_c_port}" write-all "${RA_MATCHED_DIR}/list.txt" "${RA_MATCHED_DIR}"
                RESULT_VARIABLE _ra_m_rc ERROR_VARIABLE _ra_m_err OUTPUT_QUIET)
            if(NOT _ra_m_rc EQUAL 0)
                set(_ra_m_ok OFF)
                string(STRIP "${_ra_m_err}" _ra_m_err)
                message(STATUS "red-asphalt: ${_ra_m_err}; matched bodies left out (RA79)")
            endif()
        endif()
        if(_ra_m_ok)
            # RA80: a matched body with resume points or C call tags is
            # compiled from its translation, transformed at build time
            set(_ra_m_jobs "")
            foreach(_ra_r ${RA_DECOMP_MATCHED_RESUME})
                string(REPLACE "|" ";" _ra_r "${_ra_r}")
                list(GET _ra_r 0 _ra_r_file)
                list(GET _ra_r 1 _ra_r_tag)
                list(APPEND _ra_m_jobs "${RA_MATCHED_DIR}/${_ra_r_file}|${RA_RESUME_DIR}/${_ra_r_tag}.c")
            endforeach()
            ra_transform_bodies(matched ${_ra_m_jobs})
            set_source_files_properties(${RA_DECOMP_MATCHED_SRCS} PROPERTIES
                INCLUDE_DIRECTORIES "${RA_DECOMP_ROOT}/decomp/include_port"
                COMPILE_OPTIONS "$<$<NOT:$<C_COMPILER_ID:MSVC>>:-fwrapv;-w>")
            list(APPEND RA_DECOMP_BODY_SRCS ${RA_DECOMP_MATCHED_SRCS})
            set(RA_DECOMP_MATCHED_ON ON)
            foreach(_ra_acc ${RA_DECOMP_MATCHED_ACCEPTED})
                string(REPLACE "|" ";" _ra_acc "${_ra_acc}")
                list(GET _ra_acc 0 _ra_acc_file)
                list(GET _ra_acc 1 _ra_acc_name)
                list(GET _ra_acc 2 _ra_acc_pin)
                file(SHA256 "${RA_MATCHED_DIR}/${_ra_acc_file}" _ra_acc_hash)
                string(SUBSTRING "${_ra_acc_hash}" 0 16 _ra_acc_hash)
                string(TOUPPER "${_ra_acc_hash}" _ra_acc_hash)
                if(NOT _ra_acc_hash STREQUAL _ra_acc_pin)
                    message(WARNING "red-asphalt: the translation of ${_ra_acc_file} changed since "
                                    "${_ra_acc_name} was accepted; that port stays opt-in")
                    string(APPEND RA_DECOMP_CHANGED ",${_ra_acc_name}")
                endif()
            endforeach()
            list(LENGTH RA_DECOMP_MATCHED _ra_m_n)
            message(STATUS "red-asphalt: ${_ra_m_n} matched decomp functions translated (RA79)")
        endif()
    endif()
    # RA40: an accepted body is on by default only while its source is
    # the one it was checked with (the pin in decomp_calls.toml; RA41: the
    # hand-wired leaves too). A missing source counts as changed.
    foreach(_ra_acc ${RA_DECOMP_ACCEPTED})
        string(REPLACE "|" ";" _ra_acc "${_ra_acc}")
        list(GET _ra_acc 0 _ra_acc_file)
        list(GET _ra_acc 1 _ra_acc_name)
        list(GET _ra_acc 2 _ra_acc_pin)
        set(_ra_acc_src "${RA_DECOMP_ROOT}/decomp/src_nonmatching/${_ra_acc_file}")
        set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${_ra_acc_src}")
        set(_ra_acc_hash "missing")
        if(EXISTS "${_ra_acc_src}")
            file(SHA256 "${_ra_acc_src}" _ra_acc_hash)
        endif()
        string(SUBSTRING "${_ra_acc_hash}" 0 16 _ra_acc_hash)
        string(TOUPPER "${_ra_acc_hash}" _ra_acc_hash)
        if(NOT _ra_acc_hash STREQUAL _ra_acc_pin)
            message(WARNING "red-asphalt: ${_ra_acc_file} changed since ${_ra_acc_name} was "
                            "accepted; that port stays opt-in (check it, then thunk_gen.py accept)")
            string(APPEND RA_DECOMP_CHANGED ",${_ra_acc_name}")
        endif()
    endforeach()
    list(APPEND RA_TITLE_SOURCES "${_ra_dbody_wrapper}" ${RA_DECOMP_BODY_SRCS})
    message(STATUS "red-asphalt: decomp NON_MATCHING bodies compiled in place (RA13)")
else()
    message(STATUS "red-asphalt: decomp NON_MATCHING bodies not found; RA13 ports left out")
endif()

psxrecomp_add_game_runtime(psx-runtime
    PRELOADED_MODS_DIR "${RA_PRELOADED_MODS}"
    WINDOW_TITLE "Red Asphalt Recompiled"
    EXE_NAME "Red_Asphalt_Recompiled"
    DEFAULT_GAME_CONFIG_PATH "game.toml"
    MAX_PLAYERS 2
    GEN_MARKER "generated/SLUS_002.82_dispatch.c"
    GEN_FULL_GLOB "generated/SLUS_002.82_full_*.c"
    # RA02: native RACE / MENUS from the first visit. Generate builds this
    # audited static shard from the disc (aot/overlays.json static_output).
    GAME_OVERLAY_STATIC_C "${CMAKE_CURRENT_SOURCE_DIR}/generated/overlays_static.c"
    # RA06: the framework's generic CD-speed / fast-loading packages are not
    # shipped (public releases refuse them); Modernized fast loading is the
    # title's own redasphalt.qol.loading (RA26).
    EXCLUDE_BUILTIN_MODS psx.enhancement.cd-speed psx.enhancement.fast-loading
    EXTRAS_SOURCES ${RA_TITLE_SOURCES}
)
target_include_directories(psx-runtime PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/src/ra")
if(RA_DECOMP_BODIES)
    target_compile_definitions(psx-runtime PRIVATE RA_DECOMP_BODIES=1)
    if(RA_DECOMP_CALLS)
        target_compile_definitions(psx-runtime PRIVATE RA_DECOMP_CALLS=1)
    endif()
    if(RA_DECOMP_MATCHED_ON)
        target_compile_definitions(psx-runtime PRIVATE RA_DECOMP_MATCHED=1)
    endif()
    if(RA_DECOMP_CHANGED)
        target_compile_definitions(psx-runtime PRIVATE "RA_DBODY_CHANGED=\"${RA_DECOMP_CHANGED},\"")
    endif()
endif()

# Stage runtime configs next to the exe for direct build/ launches.
foreach(_ra_cfg game.toml game_options.toml)
    if(EXISTS "${CMAKE_CURRENT_SOURCE_DIR}/${_ra_cfg}")
        add_custom_command(TARGET psx-runtime POST_BUILD
            COMMAND ${CMAKE_COMMAND} -E copy_if_different
                "${CMAKE_CURRENT_SOURCE_DIR}/${_ra_cfg}"
                "$<TARGET_FILE_DIR:psx-runtime>/${_ra_cfg}"
            COMMENT "Staging ${_ra_cfg}"
            VERBATIM)
    endif()
endforeach()

# Host-only tests for title code (no disc, no generated C). The oracle for a
# native port is the matching decomp's own matched C, compiled for the host
# from RA_DECOMP_ROOT; without that checkout the oracle test is skipped.
enable_testing()
set(_ra_oracle_srcs
    "${RA_DECOMP_ROOT}/decomp/src/main/main_8001448C.c"
    "${RA_DECOMP_ROOT}/decomp/src/main/main_8001476C.c")
set(_ra_have_oracle ON)
foreach(_s IN LISTS _ra_oracle_srcs)
    if(NOT EXISTS "${_s}")
        set(_ra_have_oracle OFF)
    endif()
endforeach()
if(_ra_have_oracle)
    add_library(ra-decomp-oracle STATIC EXCLUDE_FROM_ALL ${_ra_oracle_srcs})
    target_include_directories(ra-decomp-oracle PRIVATE
        "${RA_DECOMP_ROOT}/decomp/third_party/psyq-4.0/include")
    target_compile_options(ra-decomp-oracle PRIVATE -fwrapv -w)
    add_executable(ra-native-test EXCLUDE_FROM_ALL
        tests/native/test_native_geometry.c
        tests/native/guest_mem_stub.c
        src/ra/guest_mem.c
        src/ra/native/main_geometry.c)
    target_include_directories(ra-native-test PRIVATE src/ra "${PSXRECOMP_ROOT}/runtime/include")
    target_compile_definitions(ra-native-test PRIVATE RA_HOST_TEST=1)
    target_compile_options(ra-native-test PRIVATE -fwrapv)
    target_link_libraries(ra-native-test PRIVATE ra-decomp-oracle)
    add_test(NAME ra_native_geometry COMMAND ra-native-test)

    # RA12 RACE ports. The decomp's race sources include its own headers; plain
    # char is unsigned in the original toolchain; its globals are tentative
    # definitions repeated across files (-fcommon merges them).
    set(_ra_race_oracle_srcs)
    foreach(_a 800679F4 800689BC 80069E44 80069E88 8006D6E0 8007E610 8007F964)
        list(APPEND _ra_race_oracle_srcs "${RA_DECOMP_ROOT}/decomp/src/race/race_${_a}.c")
    endforeach()
    add_library(ra-decomp-oracle-race STATIC EXCLUDE_FROM_ALL ${_ra_race_oracle_srcs})
    target_include_directories(ra-decomp-oracle-race PRIVATE
        "${RA_DECOMP_ROOT}/decomp/include"
        "${RA_DECOMP_ROOT}/decomp/third_party/psyq-4.0/include")
    target_compile_options(ra-decomp-oracle-race PRIVATE -fwrapv -funsigned-char -fcommon -w)
    add_executable(ra-native-race-test EXCLUDE_FROM_ALL
        tests/native/test_native_race.c
        tests/native/guest_mem_stub.c
        src/ra/guest_mem.c
        src/ra/native/race_physics.c)
    target_include_directories(ra-native-race-test PRIVATE src/ra "${PSXRECOMP_ROOT}/runtime/include")
    target_compile_definitions(ra-native-race-test PRIVATE RA_HOST_TEST=1)
    target_compile_options(ra-native-race-test PRIVATE -fwrapv)
    # race_8007F964.c forms a record address through (unsigned int) of a
    # pointer, exact on the 32-bit original; keep the test's data below 4 GiB.
    if(MINGW)
        target_link_options(ra-native-race-test PRIVATE -fcommon
            -Wl,--image-base,0x10000000 -Wl,--disable-dynamicbase -Wl,--disable-high-entropy-va)
    else()
        target_link_options(ra-native-race-test PRIVATE -fcommon -no-pie)
        target_compile_options(ra-native-race-test PRIVATE -fno-pie)
        target_compile_options(ra-decomp-oracle-race PRIVATE -fno-pie)
    endif()
    target_link_libraries(ra-native-race-test PRIVATE ra-decomp-oracle-race)
    add_test(NAME ra_native_race COMMAND ra-native-race-test)

    # RA14 RACE ports that call guest functions: the decomp's source of each
    # port, with its callees replaced by the test's doubles.
    set(_ra_calls_oracle_srcs)
    foreach(_a 80066B10 800688F0 80068AA4)
        list(APPEND _ra_calls_oracle_srcs "${RA_DECOMP_ROOT}/decomp/src/race/race_${_a}.c")
    endforeach()
    add_library(ra-decomp-oracle-calls STATIC EXCLUDE_FROM_ALL ${_ra_calls_oracle_srcs})
    target_include_directories(ra-decomp-oracle-calls PRIVATE
        "${RA_DECOMP_ROOT}/decomp/include"
        "${RA_DECOMP_ROOT}/decomp/third_party/psyq-4.0/include")
    target_compile_options(ra-decomp-oracle-calls PRIVATE -fwrapv -funsigned-char -fcommon -w)
    # race_800688F0.c includes only race.h, whose array of struct RacePolyFT4
    # (defined in main.h) the original compiler accepted incomplete; modern
    # GCC needs main.h first (declarations only).
    set_source_files_properties("${RA_DECOMP_ROOT}/decomp/src/race/race_800688F0.c"
        PROPERTIES COMPILE_OPTIONS "-include;main.h")
    add_executable(ra-native-calls-test EXCLUDE_FROM_ALL
        tests/native/test_native_calls.c
        tests/native/guest_mem_stub.c
        src/ra/guest_mem.c
        src/ra/native/race_calls.c)
    target_include_directories(ra-native-calls-test PRIVATE src/ra "${PSXRECOMP_ROOT}/runtime/include")
    target_compile_definitions(ra-native-calls-test PRIVATE RA_HOST_TEST=1)
    target_compile_options(ra-native-calls-test PRIVATE -fwrapv)
    target_link_libraries(ra-native-calls-test PRIVATE ra-decomp-oracle-calls)
    add_test(NAME ra_native_calls COMMAND ra-native-calls-test)
else()
    message(STATUS "red-asphalt: decomp checkout not found at ${RA_DECOMP_ROOT}; oracle tests skipped")
endif()

# RA23 controls (src/ra/input.c): pad transform and rumble rules on stub RAM.
add_executable(ra-input-test EXCLUDE_FROM_ALL
    tests/native/test_input.c
    tests/native/guest_mem_stub.c
    src/ra/guest_mem.c)
target_include_directories(ra-input-test PRIVATE src/ra "${PSXRECOMP_ROOT}/runtime/include")
target_compile_definitions(ra-input-test PRIVATE RA_HOST_TEST=1)
target_compile_options(ra-input-test PRIVATE -fwrapv)
add_test(NAME ra_input COMMAND ra-input-test)

# RA13: the write journal behind decomp bodies compiled in place; with the
# decomp checkout, the bodies themselves on stub RAM.
add_executable(ra-journal-test EXCLUDE_FROM_ALL
    tests/native/test_journal.c
    tests/native/guest_mem_stub.c
    src/ra/guest_mem.c)
target_include_directories(ra-journal-test PRIVATE src/ra "${PSXRECOMP_ROOT}/runtime/include")
target_compile_definitions(ra-journal-test PRIVATE RA_HOST_TEST=1)
target_compile_options(ra-journal-test PRIVATE -fwrapv)
if(RA_DECOMP_BODIES)
    target_sources(ra-journal-test PRIVATE ${RA_DECOMP_LEAF_SRCS})
    target_compile_definitions(ra-journal-test PRIVATE RA_TEST_BODIES=1)
endif()
add_test(NAME ra_journal COMMAND ra-journal-test)
