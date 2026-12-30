#pragma once
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <openssl/sha.h>

class CycleMonitor {
    SHA256_CTX digest;
    unsigned char buffer[65536];
    size_t used = 0;
    uint64_t cycles = 0;
    bool enabled = false;
    bool position_known = false;
    bool committed_position_known = false;
    uint32_t committed_position = 0;

    static void failed() {
        std::printf("RESULT FAIL kind=TRACE_DIGEST_ERROR\n");
        std::exit(0);
    }

    void flush() {
        if (used && SHA256_Update(&digest, buffer, used) != 1) failed();
        used = 0;
    }

    void word(uint32_t value) {
        if (used + 4 > sizeof(buffer)) flush();
        for (unsigned shift = 0; shift < 32; shift += 8)
            buffer[used++] = static_cast<unsigned char>(value >> shift);
    }

    template <typename Words>
    void beat(const Words& words) {
        for (unsigned index = 0; index < 16; ++index) word(words[index]);
    }

public:
    void commit_position(uint32_t position) {
        committed_position = position;
        committed_position_known = true;
    }

    const char* position_violation(bool reset, bool accepted, uint32_t position) {
        if (reset) {
            committed_position_known = false;
            return nullptr;
        }
        if (committed_position_known && position != committed_position) return "POS_NOT_STABLE";
        if (accepted) committed_position_known = false;
        return nullptr;
    }

    static const char* violation(bool reset, bool in_flight, bool ready, bool output_valid) {
        if (!reset && in_flight && ready) return "PROTOCOL_IN_READY_DURING_STEP";
        if (!reset && !in_flight && output_valid) return "PROTOCOL_OUTPUT_OUTSIDE_STEP";
        return nullptr;
    }

    void enable() {
        enabled = true;
        if (SHA256_Init(&digest) != 1) failed();
        word(1);
    }

    template <typename Model>
    void sample(const Model& model) {
        if (!enabled) return;
        ++cycles;
        if (model.rst) {
            word(1);
            position_known = false;
            return;
        }
        uint32_t flags = (bool(model.in_ready) << 1)
            | (bool(model.wm_req_valid) << 2) | (bool(model.sm_req_valid) << 3)
            | (bool(model.out_valid) << 4) | (bool(model.in_valid) << 5)
            | (bool(model.wm_req_ready) << 6) | (bool(model.wm_rsp_valid) << 7)
            | (bool(model.sm_req_ready) << 8) | (bool(model.sm_rsp_valid) << 9)
            | (bool(model.out_ready) << 10) | (position_known << 11)
            | ((model.sm_req_valid && model.sm_req_we) << 12)
            | ((model.out_valid && model.out_last) << 13);
        word(flags);
        word(model.cfg_layers);
        word(model.cfg_vocab);
        if (model.in_valid) {
            word(model.in_token);
            word(model.in_first);
            word(model.in_pos);
        }
        if (model.wm_req_valid) word(model.wm_req_addr);
        if (model.wm_rsp_valid) beat(model.wm_rsp_data);
        if (model.sm_req_valid) {
            word(model.sm_req_addr);
            if (model.sm_req_we) beat(model.sm_req_wdata);
        }
        if (model.sm_rsp_valid) beat(model.sm_rsp_data);
        if (model.out_valid) {
            word(model.out_logit);
            if (model.out_last) word(model.out_token);
        }
        if (position_known) word(model.pos);
        if (model.in_valid && model.in_ready) position_known = false;
        if (model.out_valid && model.out_ready && model.out_last) position_known = true;
    }

    void report() {
        if (!enabled) return;
        flush();
        unsigned char value[SHA256_DIGEST_LENGTH];
        if (SHA256_Final(value, &digest) != 1) failed();
        std::printf("CYCLE_TRACE version=1 cycles=%llu sha256=", static_cast<unsigned long long>(cycles));
        for (unsigned index = 0; index < sizeof(value); ++index) std::printf("%02x", value[index]);
        std::printf("\n");
    }
};
