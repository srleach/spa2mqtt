// Framework-free core of the spa_bus component: CRC, framing, cipher, field decode, bus
// arbitration and setpoint control. No ESPHome headers, so it is compiled and tested on the
// host (tests/cpp) against the same capture fixtures as the Python bridge.
//
// Semantics mirror spa2mqtt/protocol, spa2mqtt/definitions/model.py (FieldDef.decode),
// spa2mqtt/tub/bus.py and spa2mqtt/tub/control.py. See docs/protocol.md and docs/design.md.
#pragma once

#include <cstddef>
#include <cstdint>
#include <deque>
#include <set>
#include <string>
#include <utility>
#include <vector>

namespace spa_proto {

constexpr uint8_t FLAG = 0x7E;
constexpr uint8_t MIN_LEN = 5;
constexpr uint8_t MAX_LEN = 64;
constexpr size_t MAX_PAYLOAD = MAX_LEN - MIN_LEN;

uint8_t crc8(const uint8_t *data, size_t len);

struct Frame {
  uint8_t addr{0};
  uint8_t mid{0};
  uint8_t type{0};
  uint8_t payload_len{0};
  uint8_t payload[MAX_PAYLOAD]{};
  // Serialise to wire bytes; returns the number of bytes written to out (max MAX_LEN + 2).
  size_t encode(uint8_t *out) const;
};

struct DecoderStats {
  uint32_t frames{0};
  uint32_t crc_errors{0};
  uint32_t resyncs{0};
  uint32_t bytes_dropped{0};
};

// Same algorithm as spa2mqtt.protocol.framing.FrameDecoder: frames by LEN, verifies end flag
// and CRC, leaves the closing flag in place (it may be shared as the next start flag).
class FrameDecoder {
 public:
  // Push one byte. Returns true when a frame was completed; read it with frame().
  bool push(uint8_t byte);
  const Frame &frame() const { return frame_; }
  DecoderStats stats;

 private:
  bool scan_();
  uint8_t buf_[2 * (MAX_LEN + 2)]{};
  size_t n_{0};
  Frame frame_;
};

// Status payload fold: d[j] = p[2j] ^ p[2j+1] ^ 1. Returns decoded length.
size_t fold(const uint8_t *payload, size_t len, uint8_t *out);
// Remove the per-frame key: out[i] = p[i] ^ p[0] (out[0] = 0). Returns len. protocol.md §3.3.
size_t unkey(const uint8_t *payload, size_t len, uint8_t *out);

enum class StatusDecode : uint8_t { FOLD, UNKEY, DECRYPT };
void cc_encode(uint8_t code, uint8_t key, uint8_t out[2]);
int cc_decode(const uint8_t *payload, size_t len);  // -1 if too short

enum class FieldKind : uint8_t { BOOL, NUMBER, ENUM };

struct FieldDef {
  uint8_t byte{0};
  uint8_t length{1};
  uint32_t xor_{0};
  int8_t bit{-1};
  uint8_t shift{0};
  uint32_t mask{0xFFFFFFFF};
  bool has_scale{false};
  float scale{1.0f};
  float offset{0.0f};
  std::vector<uint32_t> invalid;
  std::vector<std::pair<uint32_t, std::string>> map;
  uint8_t frame{0};  // 0 = the status frame, n = the n-th extra frame (SpaCore::add_extra_frame)

  FieldKind kind() const {
    if (bit >= 0) return FieldKind::BOOL;
    if (!map.empty()) return FieldKind::ENUM;
    return FieldKind::NUMBER;
  }
};

struct FieldValue {
  bool valid{false};
  FieldKind kind{FieldKind::NUMBER};
  bool b{false};
  float number{0.0f};
  const std::string *text{nullptr};
  bool operator==(const FieldValue &o) const;
  bool operator!=(const FieldValue &o) const { return !(*this == o); }
};

FieldValue decode_field(const FieldDef &f, const uint8_t *decoded, size_t len);

enum class BusState : uint8_t { LISTEN, CLAIMING, REQUESTED, READY };
const char *bus_state_name(BusState s);

struct BusConfig {
  uint8_t client_mid{0xBF};
  uint8_t magic[2]{0xF1, 0x73};
  uint16_t dormant_threshold{5};
  int command_type{-1};
};

// Sans-IO port of spa2mqtt.tub.bus.BusClient. handle() returns frames to send; it never
// produces any while transmit_enabled is false.
class BusClient {
 public:
  BusConfig config;
  bool transmit_enabled{false};
  BusState state{BusState::LISTEN};
  int channel{-1};
  std::set<uint8_t> polled;
  std::set<uint8_t> active;
  uint32_t commands_seen{0};
  std::deque<uint8_t> queue;

  bool enqueue_press(uint8_t code);  // false if transmit is disabled
  std::vector<Frame> handle(const Frame &f);
  int last_panel_code{0};

 private:
  int dormant_() const;
  bool replied_to_last_cts_{false};
  uint32_t request_age_{0};
};

// Port of spa2mqtt.tub.control.SetpointController.
class SetpointController {
 public:
  uint8_t up{0x01}, down{0x02};
  float step{0.5f}, minimum{0.0f}, maximum{100.0f};
  uint16_t confirm_frames{3}, max_attempts{40};
  bool has_target{false};
  float target{0.0f};
  uint16_t attempts{0};

  uint16_t wake_presses{0};

  float set_target(float value);
  // Called on every status frame. Returns a button code to press, or -1.
  // set_mode: -1 = the tub has no set-mode field, 0/1 = its current value.
  // press_queued: our last press has not been sent yet; do not judge it.
  int on_status(bool valid, float setpoint, int set_mode = -1, bool press_queued = false);

 private:
  bool pending_{false};
  uint16_t wait_{0};
  float at_press_{0.0f};
  int mode_at_press_{-1};
};

enum class ToggleAction : uint8_t { NONE, PRESS, DONE, GAVE_UP };

// Port of spa2mqtt.tub.control.ToggleController: drive an on/off state with a toggle button by
// pressing and reading the state back. Called on every status frame.
class ToggleController {
 public:
  uint16_t confirm_frames{10};
  uint8_t max_presses{3};
  int target{-1};  // -1 none, 0 off, 1 on
  uint8_t presses{0};
  ToggleAction last{ToggleAction::NONE};

  void set_target(bool on) {
    target = on ? 1 : 0;
    presses = 0;
    pending_ = false;
  }
  void cancel() {
    target = -1;
    pending_ = false;
  }
  // state / off_state: -1 unknown (or no off field), 0/1 the field's value. progress: the
  // progress field's value (an invalid value when the switch has none). PRESS means press now.
  ToggleAction on_status(int state, const FieldValue &progress, int off_state, bool press_queued);

 private:
  bool pending_{false};
  uint16_t wait_{0};
  FieldValue progress_at_press_;
};

// Port of spa2mqtt.tub.control.PresetController: reach a mode (an enum field) by pressing a
// button that steps through the modes, pressing again as soon as the mode changes.
class PresetController {
 public:
  uint16_t confirm_frames{10};
  uint16_t off_confirm_frames{25};
  uint8_t max_presses{14};
  bool has_off_option{false};
  std::string off_option;
  bool has_target{false};
  std::string target;
  uint8_t presses{0};
  ToggleAction last{ToggleAction::NONE};

  void set_target(const std::string &option) {
    target = option;
    has_target = true;
    presses = 0;
    pending_ = false;
  }
  void cancel() {
    has_target = false;
    pending_ = false;
  }
  // value: the enum field (invalid until its frame has been seen). PRESS means press now.
  ToggleAction on_status(const FieldValue &value, bool press_queued);

 private:
  bool pending_{false};
  uint16_t wait_{0};
  FieldValue at_press_;
};

}  // namespace spa_proto

namespace spa_proto {

inline FieldDef make_field(uint8_t byte, uint8_t length, uint32_t xor_, int8_t bit, uint8_t shift, uint32_t mask,
                           bool has_scale, float scale, float offset, std::vector<uint32_t> invalid,
                           std::vector<std::pair<uint32_t, std::string>> map, uint8_t frame = 0) {
  FieldDef f;
  f.frame = frame;
  f.byte = byte;
  f.length = length;
  f.xor_ = xor_;
  f.bit = bit;
  f.shift = shift;
  f.mask = mask;
  f.has_scale = has_scale;
  f.scale = scale;
  f.offset = offset;
  f.invalid = std::move(invalid);
  f.map = std::move(map);
  return f;
}

// What SpaCore::on_frame decoded from a frame.
enum class Decoded : uint8_t { NONE, STATUS, EXTRA };

// Everything except I/O and entities: definition tables, decoder, bus and setpoint state.
// SpaBus (ESPHome) and the host test both drive this class.
class SpaCore {
 public:
  void set_status_type(uint8_t type, uint8_t length, StatusDecode decode = StatusDecode::FOLD) {
    status_type_ = type;
    status_length_ = length;
    status_decode_ = decode;
  }
  void set_command_type(uint8_t type) { bus.config.command_type = type; }
  // DECRYPT: plain[i] = unkeyed[i] ^ stream[i] (protocol.md §3.3).
  void set_status_stream(std::vector<uint8_t> stream) { status_stream_ = std::move(stream); }
  void set_bus_params(uint8_t mid, uint8_t m0, uint8_t m1, uint16_t threshold) {
    bus.config.client_mid = mid;
    bus.config.magic[0] = m0;
    bus.config.magic[1] = m1;
    bus.config.dormant_threshold = threshold;
  }
  // A frame other than the status frame that carries fields (J235: the CA lights frame), decoded
  // with the pairwise fold. Fields with frame = n (1-based, in call order) index it. Mirrors
  // TubDefinition.extra_frames / decode_frame in the Python bridge.
  uint8_t add_extra_frame(uint8_t type, uint8_t length) {
    extra_frames_.push_back({type, length, 0});
    return static_cast<uint8_t>(extra_frames_.size());
  }
  size_t add_field(FieldDef f) {
    fields.push_back(std::move(f));
    values.emplace_back();
    changed.push_back(false);
    return fields.size() - 1;
  }
  void set_transmit(bool enabled) { bus.transmit_enabled = enabled; }

  // Process one frame. Returns STATUS for a valid status frame and EXTRA for a valid extra
  // frame (values/changed updated; changed is set only for that frame's fields), else NONE.
  // Frames to transmit are appended to tx (always empty unless transmit is enabled).
  Decoded on_frame(const Frame &f, std::vector<Frame> &tx) {
    auto out = bus.handle(f);
    tx.insert(tx.end(), out.begin(), out.end());
    if (f.mid != 0xAF) return Decoded::NONE;
    if (f.type != status_type_) return on_extra_frame_(f) ? Decoded::EXTRA : Decoded::NONE;
    uint8_t decoded[MAX_PAYLOAD];
    size_t n;
    if (status_decode_ == StatusDecode::FOLD) {
      n = fold(f.payload, f.payload_len, decoded);
    } else {
      n = unkey(f.payload, f.payload_len, decoded);
      if (status_decode_ == StatusDecode::DECRYPT)
        for (size_t i = 0; i < n && i < status_stream_.size(); i++) decoded[i] ^= status_stream_[i];
    }
    if (n < status_length_) {
      bad_status_frames++;
      return Decoded::NONE;
    }
    status_frames++;
    apply_(0, decoded, n, status_frames == 1);
    for (auto &sp : setpoints) {
      const FieldValue &v = values[sp.field];
      int mode = -1;
      if (sp.mode_field >= 0) {
        const FieldValue &m = values[static_cast<size_t>(sp.mode_field)];
        if (m.valid && m.kind == FieldKind::BOOL) mode = m.b ? 1 : 0;
      }
      const int code = sp.ctl.on_status(v.valid && v.kind == FieldKind::NUMBER, v.number, mode, !bus.queue.empty());
      if (code >= 0) bus.enqueue_press(static_cast<uint8_t>(code));
    }
    // Switches read the merged values: a field may come from an extra frame (the lights).
    for (auto &sw : switches) {
      const FieldValue none;
      const ToggleAction a = sw.ctl.on_status(bool_of_(sw.field), sw.progress_field >= 0 ? values[sw.progress_field] : none,
                                              sw.off_field >= 0 ? bool_of_(static_cast<size_t>(sw.off_field)) : -1,
                                              !bus.queue.empty());
      if (a == ToggleAction::PRESS) bus.enqueue_press(sw.code);
    }
    for (auto &sel : selects) {
      if (sel.ctl.on_status(values[sel.field], !bus.queue.empty()) == ToggleAction::PRESS) bus.enqueue_press(sel.code);
    }
    return Decoded::STATUS;
  }

  std::vector<FieldDef> fields;
  std::vector<FieldValue> values;
  std::vector<bool> changed;
  struct SetpointBinding {
    size_t field;
    int mode_field;  // -1 when the definition names no set-mode field
    SetpointController ctl;
  };
  std::vector<SetpointBinding> setpoints;
  struct SwitchBinding {
    size_t field;
    int off_field;       // -1: "off" is reached when field reads false
    int progress_field;  // -1: none
    uint8_t code;        // the toggle button
    ToggleController ctl;
  };
  std::vector<SwitchBinding> switches;
  struct SelectBinding {
    size_t field;  // an enum field
    uint8_t code;  // the button that steps it
    PresetController ctl;
  };
  std::vector<SelectBinding> selects;
  BusClient bus;
  uint32_t status_frames{0};
  uint32_t bad_status_frames{0};

 private:
  uint8_t status_type_{0xC4};
  uint8_t status_length_{16};
  StatusDecode status_decode_{StatusDecode::FOLD};
  std::vector<uint8_t> status_stream_;
  struct ExtraFrame {
    uint8_t type;
    uint8_t length;  // minimum raw payload length (shorter frames are counted bad)
    uint32_t seen;
  };
  std::vector<ExtraFrame> extra_frames_;

  int bool_of_(size_t field) const {
    const FieldValue &v = values[field];
    return (v.valid && v.kind == FieldKind::BOOL) ? (v.b ? 1 : 0) : -1;
  }

  // Decode the fields of one frame (0 = status, n = extra frame n). Fields of other frames keep
  // their values and are marked unchanged, so publish(false) sends only this frame's changes.
  void apply_(uint8_t frame, const uint8_t *decoded, size_t n, bool first) {
    for (size_t i = 0; i < fields.size(); i++) {
      if (fields[i].frame != frame) {
        changed[i] = false;
        continue;
      }
      FieldValue v = decode_field(fields[i], decoded, n);
      changed[i] = first || v != values[i];
      values[i] = v;
    }
  }

  bool on_extra_frame_(const Frame &f) {
    for (size_t k = 0; k < extra_frames_.size(); k++) {
      ExtraFrame &x = extra_frames_[k];
      if (x.type != f.type) continue;
      if (f.payload_len < x.length) {
        bad_status_frames++;
        return false;
      }
      uint8_t decoded[MAX_PAYLOAD];
      const size_t n = fold(f.payload, f.payload_len, decoded);
      x.seen++;
      apply_(static_cast<uint8_t>(k + 1), decoded, n, x.seen == 1);
      return true;
    }
    return false;
  }
};

}  // namespace spa_proto
