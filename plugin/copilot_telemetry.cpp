// Plugin de telemetría ETS2/ATS (SCS SDK 1.14) -> JSON por UDP (127.0.0.1:25560), 2 Hz + eventos al instante. Para el copiloto.
#include <winsock2.h>
#include <windows.h>
#include <cstdio>
#include <cstring>
#include <string>
#include "scssdk_telemetry.h"
#include "eurotrucks2/scssdk_telemetry_eut2.h"
#include "common/scssdk_telemetry_common_channels.h"
#include "common/scssdk_telemetry_truck_common_channels.h"
#include "common/scssdk_telemetry_job_common_channels.h"
#include "common/scssdk_telemetry_common_gameplay_events.h"

static SOCKET g_sock = INVALID_SOCKET;
static sockaddr_in g_dst;
static scs_log_t g_log = nullptr;

static struct {
    float speed=0, rpm=0, fuel=0, fuel_range=0, odometer=0;
    float nav_dist=0, nav_time=0, nav_limit=0, cruise=0;
    float wear_engine=0, wear_trans=0, wear_cabin=0, wear_chassis=0, wear_wheels=0, cargo_damage=0;
    int gear=0; int rest=0; unsigned game_time=0;
    bool lbl=false, rbl=false, park=false, engine=false, lowb=false, highb=false, air_warn=false;
    double x=0,y=0,z=0; float heading=0, pitch=0, roll=0;
    bool paused=true;
} S;

static std::string g_job;     // JSON fragment del trabajo actual
static std::string g_truck;   // JSON fragment del camión
static std::string g_events;  // eventos pendientes (JSON array items)

static std::string esc(const char *s) {
    std::string o;
    for (; s && *s; ++s) {
        if (*s=='"'||*s=='\\') { o += '\\'; o += *s; }
        else if ((unsigned char)*s < 0x20) o += ' ';
        else o += *s;
    }
    return o;
}

static std::string attrs_json(const scs_named_value_t *a) {
    std::string o = "{";
    bool first = true;
    for (; a && a->name; ++a) {
        char buf[64]; std::string v;
        switch (a->value.type) {
            case SCS_VALUE_TYPE_string: v = std::string("\"") + esc(a->value.value_string.value) + "\""; break;
            case SCS_VALUE_TYPE_s32: snprintf(buf,64,"%d",a->value.value_s32.value); v=buf; break;
            case SCS_VALUE_TYPE_u32: snprintf(buf,64,"%u",a->value.value_u32.value); v=buf; break;
            case SCS_VALUE_TYPE_u64: snprintf(buf,64,"%llu",(unsigned long long)a->value.value_u64.value); v=buf; break;
            case SCS_VALUE_TYPE_float: snprintf(buf,64,"%.3f",a->value.value_float.value); v=buf; break;
            case SCS_VALUE_TYPE_double: snprintf(buf,64,"%.3f",a->value.value_double.value); v=buf; break;
            case SCS_VALUE_TYPE_bool: v = a->value.value_bool.value ? "true":"false"; break;
            default: continue;
        }
        if (!first) o += ",";
        first = false;
        o += "\"" + esc(a->name) + "\":" + v;
    }
    return o + "}";
}

static void send_state() {
    char buf[2048];
    int n = snprintf(buf, sizeof buf,
      "{\"t\":\"state\",\"paused\":%s,\"speed\":%.2f,\"rpm\":%.0f,\"gear\":%d,\"fuel\":%.1f,\"fuel_range\":%.0f,"
      "\"odo\":%.1f,\"nav_dist\":%.0f,\"nav_time\":%.0f,\"nav_limit\":%.2f,\"cruise\":%.2f,"
      "\"wear\":{\"engine\":%.3f,\"trans\":%.3f,\"cabin\":%.3f,\"chassis\":%.3f,\"wheels\":%.3f},\"cargo_damage\":%.3f,"
      "\"game_time\":%u,\"rest\":%d,\"lbl\":%d,\"rbl\":%d,\"park\":%d,\"engine_on\":%d,\"low\":%d,\"high\":%d,\"air_warn\":%d,"
      "\"x\":%.1f,\"y\":%.1f,\"z\":%.1f,\"heading\":%.4f,",
      S.paused?"true":"false", S.speed, S.rpm, S.gear, S.fuel, S.fuel_range, S.odometer, S.nav_dist, S.nav_time, S.nav_limit, S.cruise,
      S.wear_engine, S.wear_trans, S.wear_cabin, S.wear_chassis, S.wear_wheels, S.cargo_damage,
      S.game_time, S.rest, S.lbl, S.rbl, S.park, S.engine, S.lowb, S.highb, S.air_warn, S.x, S.y, S.z, S.heading);
    std::string out(buf, n);
    out += "\"job\":" + (g_job.empty() ? std::string("{}") : g_job) + ",\"truck\":" + (g_truck.empty() ? std::string("{}") : g_truck);
    out += ",\"events\":[" + g_events + "]}";
    g_events.clear();
    sendto(g_sock, out.c_str(), (int)out.size(), 0, (sockaddr*)&g_dst, sizeof g_dst);
}

#define CB(name, field, ctype, member) \
  static SCSAPI_VOID name(const scs_string_t, const scs_u32_t, const scs_value_t *v, const scs_context_t) { if (v) S.field = (ctype)v->member; }

CB(cb_speed, speed, float, value_float.value)
CB(cb_rpm, rpm, float, value_float.value)
CB(cb_gear, gear, int, value_s32.value)
CB(cb_fuel, fuel, float, value_float.value)
CB(cb_fuelr, fuel_range, float, value_float.value)
CB(cb_odo, odometer, float, value_float.value)
CB(cb_nd, nav_dist, float, value_float.value)
CB(cb_nt, nav_time, float, value_float.value)
CB(cb_nl, nav_limit, float, value_float.value)
CB(cb_cc, cruise, float, value_float.value)
CB(cb_we, wear_engine, float, value_float.value)
CB(cb_wt, wear_trans, float, value_float.value)
CB(cb_wc, wear_cabin, float, value_float.value)
CB(cb_wch, wear_chassis, float, value_float.value)
CB(cb_ww, wear_wheels, float, value_float.value)
CB(cb_cd, cargo_damage, float, value_float.value)
CB(cb_gt, game_time, unsigned, value_u32.value)
CB(cb_rest, rest, int, value_s32.value)
CB(cb_lbl, lbl, bool, value_bool.value)
CB(cb_rbl, rbl, bool, value_bool.value)
CB(cb_park, park, bool, value_bool.value)
CB(cb_eng, engine, bool, value_bool.value)
CB(cb_low, lowb, bool, value_bool.value)
CB(cb_high, highb, bool, value_bool.value)
CB(cb_air, air_warn, bool, value_bool.value)

static SCSAPI_VOID cb_place(const scs_string_t, const scs_u32_t, const scs_value_t *v, const scs_context_t) {
    if (!v) return;
    S.x = v->value_dplacement.position.x; S.y = v->value_dplacement.position.y; S.z = v->value_dplacement.position.z;
    S.heading = v->value_dplacement.orientation.heading;
}

static SCSAPI_VOID ev_pause(const scs_event_t e, const void *, const scs_context_t) { S.paused = (e == SCS_TELEMETRY_EVENT_paused); }

static SCSAPI_VOID ev_config(const scs_event_t, const void *info, const scs_context_t) {
    const scs_telemetry_configuration_t *c = (const scs_telemetry_configuration_t*)info;
    if (!c || !c->id) return;
    if (!strcmp(c->id, "job")) g_job = attrs_json(c->attributes);
    else if (!strcmp(c->id, "truck")) g_truck = attrs_json(c->attributes);
}

static SCSAPI_VOID ev_gameplay(const scs_event_t, const void *info, const scs_context_t) {
    const scs_telemetry_gameplay_event_t *g = (const scs_telemetry_gameplay_event_t*)info;
    if (!g || !g->id) return;
    if (!g_events.empty()) g_events += ",";
    g_events += "{\"id\":\"" + esc(g->id) + "\",\"a\":" + attrs_json(g->attributes) + "}";
    if (!strcmp(g->id, "job.delivered") || !strcmp(g->id, "job.cancelled")) g_job.clear();
}

static DWORD g_last = 0;
static SCSAPI_VOID ev_frame_end(const scs_event_t, const void *, const scs_context_t) {
    DWORD now = GetTickCount();
    if (now - g_last < 500 && g_events.empty()) return;   // 2 Hz, eventos al instante
    g_last = now;
    send_state();
}

SCSAPI_RESULT scs_telemetry_init(const scs_u32_t version, const scs_telemetry_init_params_t *const params) {
    if (version != SCS_TELEMETRY_VERSION_1_01 && version != SCS_TELEMETRY_VERSION_1_00) return SCS_RESULT_unsupported;
    const scs_telemetry_init_params_v101_t *p = (const scs_telemetry_init_params_v101_t*)params;
    g_log = p->common.log;
    WSADATA w; WSAStartup(MAKEWORD(2,2), &w);
    g_sock = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
    memset(&g_dst, 0, sizeof g_dst);
    g_dst.sin_family = AF_INET; g_dst.sin_port = htons(25560); g_dst.sin_addr.s_addr = inet_addr("127.0.0.1");

    p->register_for_event(SCS_TELEMETRY_EVENT_paused, ev_pause, nullptr);
    p->register_for_event(SCS_TELEMETRY_EVENT_started, ev_pause, nullptr);
    p->register_for_event(SCS_TELEMETRY_EVENT_configuration, ev_config, nullptr);
    p->register_for_event(SCS_TELEMETRY_EVENT_gameplay, ev_gameplay, nullptr);
    p->register_for_event(SCS_TELEMETRY_EVENT_frame_end, ev_frame_end, nullptr);

    const scs_u32_t F = SCS_TELEMETRY_CHANNEL_FLAG_none;
    #define REG(ch, type, cb) p->register_for_channel(ch, SCS_U32_NIL, type, F, cb, nullptr)
    REG(SCS_TELEMETRY_TRUCK_CHANNEL_speed, SCS_VALUE_TYPE_float, cb_speed);
    REG(SCS_TELEMETRY_TRUCK_CHANNEL_engine_rpm, SCS_VALUE_TYPE_float, cb_rpm);
    REG(SCS_TELEMETRY_TRUCK_CHANNEL_engine_gear, SCS_VALUE_TYPE_s32, cb_gear);
    REG(SCS_TELEMETRY_TRUCK_CHANNEL_fuel, SCS_VALUE_TYPE_float, cb_fuel);
    REG(SCS_TELEMETRY_TRUCK_CHANNEL_fuel_range, SCS_VALUE_TYPE_float, cb_fuelr);
    REG(SCS_TELEMETRY_TRUCK_CHANNEL_odometer, SCS_VALUE_TYPE_float, cb_odo);
    REG(SCS_TELEMETRY_TRUCK_CHANNEL_navigation_distance, SCS_VALUE_TYPE_float, cb_nd);
    REG(SCS_TELEMETRY_TRUCK_CHANNEL_navigation_time, SCS_VALUE_TYPE_float, cb_nt);
    REG(SCS_TELEMETRY_TRUCK_CHANNEL_navigation_speed_limit, SCS_VALUE_TYPE_float, cb_nl);
    REG(SCS_TELEMETRY_TRUCK_CHANNEL_cruise_control, SCS_VALUE_TYPE_float, cb_cc);
    REG(SCS_TELEMETRY_TRUCK_CHANNEL_wear_engine, SCS_VALUE_TYPE_float, cb_we);
    REG(SCS_TELEMETRY_TRUCK_CHANNEL_wear_transmission, SCS_VALUE_TYPE_float, cb_wt);
    REG(SCS_TELEMETRY_TRUCK_CHANNEL_wear_cabin, SCS_VALUE_TYPE_float, cb_wc);
    REG(SCS_TELEMETRY_TRUCK_CHANNEL_wear_chassis, SCS_VALUE_TYPE_float, cb_wch);
    REG(SCS_TELEMETRY_TRUCK_CHANNEL_wear_wheels, SCS_VALUE_TYPE_float, cb_ww);
    REG(SCS_TELEMETRY_JOB_CHANNEL_cargo_damage, SCS_VALUE_TYPE_float, cb_cd);
    REG(SCS_TELEMETRY_CHANNEL_game_time, SCS_VALUE_TYPE_u32, cb_gt);
    REG(SCS_TELEMETRY_CHANNEL_next_rest_stop, SCS_VALUE_TYPE_s32, cb_rest);
    REG(SCS_TELEMETRY_TRUCK_CHANNEL_light_lblinker, SCS_VALUE_TYPE_bool, cb_lbl);
    REG(SCS_TELEMETRY_TRUCK_CHANNEL_light_rblinker, SCS_VALUE_TYPE_bool, cb_rbl);
    REG(SCS_TELEMETRY_TRUCK_CHANNEL_parking_brake, SCS_VALUE_TYPE_bool, cb_park);
    REG(SCS_TELEMETRY_TRUCK_CHANNEL_engine_enabled, SCS_VALUE_TYPE_bool, cb_eng);
    REG(SCS_TELEMETRY_TRUCK_CHANNEL_light_low_beam, SCS_VALUE_TYPE_bool, cb_low);
    REG(SCS_TELEMETRY_TRUCK_CHANNEL_light_high_beam, SCS_VALUE_TYPE_bool, cb_high);
    REG(SCS_TELEMETRY_TRUCK_CHANNEL_brake_air_pressure_warning, SCS_VALUE_TYPE_bool, cb_air);
    REG(SCS_TELEMETRY_TRUCK_CHANNEL_world_placement, SCS_VALUE_TYPE_dplacement, cb_place);

    if (g_log) g_log(SCS_LOG_TYPE_message, "[copilot_telemetry] listo: UDP 127.0.0.1:25560");
    return SCS_RESULT_ok;
}

SCSAPI_VOID scs_telemetry_shutdown(void) {
    if (g_sock != INVALID_SOCKET) { closesocket(g_sock); WSACleanup(); g_sock = INVALID_SOCKET; }
}

BOOL APIENTRY DllMain(HMODULE, DWORD, LPVOID) { return TRUE; }
