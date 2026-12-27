// Board model: reads .kicad_pcb, .kicad_pro and .kicad_dru; writes the board back with new copper.
#pragma once
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <map>
#include <set>
#include <sstream>
#include <string>
#include <vector>
using std::string; using std::vector;

// ---------- s-expressions (board, rules) ----------
struct Sx { string s; bool list = false; vector<Sx> k;
  const Sx* get(const char* n) const { for (auto& c : k) if (c.list && !c.k.empty() && c.k[0].s == n) return &c; return nullptr; }
  double num(size_t i) const { return i < k.size() ? atof(k[i].s.c_str()) : 0; }
  const string& head() const { static string e; return list && !k.empty() ? k[0].s : e; } };
inline Sx parseSx(const string& t) {
  Sx root; root.list = true; vector<Sx*> st{&root}; size_t i = 0, n = t.size();
  while (i < n) { char c = t[i];
    if (isspace((unsigned char)c)) i++;
    else if (c == '(') { st.back()->k.emplace_back(); Sx* p = &st.back()->k.back(); p->list = true; st.push_back(p); i++; }
    else if (c == ')') { if (st.size() > 1) st.pop_back(); i++; }
    else { Sx a; if (c == '"') { for (i++; i < n && t[i] != '"'; i++) { if (t[i] == '\\') i++; a.s += t[i]; } i++; }
      else while (i < n && !isspace((unsigned char)t[i]) && t[i] != '(' && t[i] != ')') a.s += t[i++];
      st.back()->k.push_back(a); } }
  return root; }

// ---------- JSON (project) ----------
struct Js { int t = 0; string s; double n = 0; vector<Js> a; vector<std::pair<string, Js>> o;   // t: 0 null 1 num 2 str 3 arr 4 obj
  const Js& operator[](const char* key) const { static Js z; for (auto& p : o) if (p.first == key) return p.second; return z; }
  double num(double d) const { return t == 1 ? n : d; } };
struct JsP { const string& t; size_t i = 0; explicit JsP(const string& x) : t(x) {}
  void ws() { while (i < t.size() && (isspace((unsigned char)t[i]) || t[i] == ',' || t[i] == ':')) i++; }
  string str() { string r; for (i++; i < t.size() && t[i] != '"'; i++) { if (t[i] == '\\') i++; r += t[i]; } i++; return r; }
  Js val() { ws(); Js j; if (i >= t.size()) return j; char c = t[i];
    if (c == '"') { j.t = 2; j.s = str(); }
    else if (c == '[') { j.t = 3; i++; for (ws(); i < t.size() && t[i] != ']'; ws()) j.a.push_back(val()); i++; }
    else if (c == '{') { j.t = 4; i++; for (ws(); i < t.size() && t[i] != '}'; ws()) { string k = str(); j.o.push_back({k, val()}); } i++; }
    else { size_t b = i; while (i < t.size() && !strchr(",]} \t\r\n", t[i])) i++; string w = t.substr(b, i - b);
      if (w != "null" && w != "true" && w != "false") { j.t = 1; j.n = atof(w.c_str()); } }
    return j; } };

struct NetClass { string name; double clr = .2, w = .2, viaD = .6, viaH = .3; int prio = 1 << 30; };
struct Pad { int net = 0, part = 0; double x, y, hx, hy, r, rot;  // half sizes, corner radius, rotation (rad)
  double hole = 0, holeLen = 0; bool npth = false, thru = false; double bound; vector<int> layers;  // copper layer indices
  // distance from a point to the pad copper (0 inside); depth < 0 inside
  double dist(double px, double py, bool* corner = nullptr) const { double c = cos(rot), s = sin(rot), dx = px - x, dy = py - y;
    double u = fabs(dx * c - dy * s) - (hx - r), v = fabs(dx * s + dy * c) - (hy - r);
    if (corner) *corner = u > 0 && v > 0; double o = hypot(std::max(u, 0.), std::max(v, 0.)) + std::min(std::max(u, v), 0.); return o - r; } };
struct Rules { double clr = 0, w = .1, viaD = .5, ann = .1, drill = .3, h2h = .25, holeClr = .25, edge = .5; };
struct Edge { double x1, y1, x2, y2; };

struct Board {
  string text; vector<string> layers; vector<int> planeNet;       // per copper layer: net of its pour or -1
  double planeMinT = .25, planeClr = .15;
  vector<string> netName; vector<NetClass> cls; Rules ru; vector<Pad> pads; vector<Edge> edges;
  double x0 = 1e9, y0 = 1e9, x1 = -1e9, y1 = -1e9; bool netByNumber = true;
  static bool glob(const char* p, const char* s) { if (!*p) return !*s;
    if (*p == '*') return glob(p + 1, s) || (*s && glob(p, s + 1)); return *s && (*p == '?' || *p == *s) && glob(p + 1, s + 1); }
  static string slurp(const string& f) { std::ifstream i(f); std::stringstream s; s << i.rdbuf(); return s.str(); }

  bool load(const string& file) {
    text = slurp(file); if (text.empty()) return false; Sx root = parseSx(text); if (root.k.empty()) return false; const Sx& b = root.k[0];
    std::map<string, int> li, ni; if (auto* l = b.get("layers")) for (auto& x : l->k) if (x.list && x.k.size() > 1) { const string& n = x.k[1].s;
      if (n.size() > 3 && n.substr(n.size() - 3) == ".Cu") { li[n] = layers.size(); layers.push_back(n); } }
    planeNet.assign(layers.size(), -1);
    for (auto& x : b.k) if (x.head() == "net") { size_t i = atoi(x.k[1].s.c_str()); if (netName.size() <= i) netName.resize(i + 1); netName[i] = x.k[2].s; ni[x.k[2].s] = i; }
    auto netOf = [&](const Sx* n) { if (!n || n->k.size() < 2) return 0; const string& s = n->k.back().s; auto it = ni.find(s); return it != ni.end() ? it->second : atoi(s.c_str()); };
    auto addE = [&](double a, double c, double d, double e) { edges.push_back({a, c, d, e}); x0 = std::min({x0, a, d}); x1 = std::max({x1, a, d}); y0 = std::min({y0, c, e}); y1 = std::max({y1, c, e}); };
    int part = 0;
    for (auto& x : b.k) { const string& h = x.head();
      if ((h == "gr_rect" || h == "gr_line" || h == "gr_arc") && x.get("layer") && x.get("layer")->k[1].s == "Edge.Cuts") {
        auto *s = x.get("start"), *e = x.get("end"), *m = x.get("mid"); double a = s->num(1), c = s->num(2), d = e->num(1), f = e->num(2);
        if (h == "gr_rect") { addE(a, c, d, c); addE(d, c, d, f); addE(d, f, a, f); addE(a, f, a, c); }
        else if (m) { addE(a, c, m->num(1), m->num(2)); addE(m->num(1), m->num(2), d, f); } else addE(a, c, d, f); }
      if (h == "zone") { vector<string> zl; if (auto* l = x.get("layer")) zl.push_back(l->k[1].s); if (auto* l = x.get("layers")) for (size_t i = 1; i < l->k.size(); i++) zl.push_back(l->k[i].s);
        const Sx* n = x.get("net"); for (auto& z : zl) if (li.count(z) && n) planeNet[li[z]] = netOf(n);
        if (auto* m = x.get("min_thickness")) planeMinT = m->num(1); if (auto* c = x.get("connect_pads")) if (auto* d = c->get("clearance")) planeClr = d->num(1); }
      if (h == "footprint") { part++; const Sx* at = x.get("at"); double fx = at->num(1), fy = at->num(2), fr = at->num(3) * M_PI / 180;
        for (auto& p : x.k) if (p.head() == "pad") { Pad q; const Sx *pa = p.get("at"), *sz = p.get("size"); double px = pa->num(1), py = pa->num(2);
          q.part = part; q.x = fx + px * cos(fr) + py * sin(fr); q.y = fy - px * sin(fr) + py * cos(fr); q.rot = pa->num(3) * M_PI / 180;
          q.hx = sz->num(1) / 2; q.hy = sz->num(2) / 2; const string& sh = p.k[3].s; q.r = 0;
          if (sh == "circle" || sh == "oval") q.r = std::min(q.hx, q.hy); else if (sh == "roundrect") q.r = std::min(q.hx, q.hy) * 2 * (p.get("roundrect_rratio") ? p.get("roundrect_rratio")->num(1) : .25);
          q.net = netOf(p.get("net")); q.npth = p.k[2].s == "np_thru_hole"; q.thru = q.npth || p.k[2].s == "thru_hole";
          if (auto* d = p.get("drill")) { if (d->k[1].s == "oval") { q.hole = std::min(d->num(2), d->num(3)); q.holeLen = std::max(d->num(2), d->num(3)); } else q.hole = q.holeLen = d->num(1); }
          q.bound = hypot(q.hx, q.hy);
          if (auto* l = p.get("layers")) for (size_t i = 1; i < l->k.size(); i++) { if (l->k[i].s == "*.Cu") for (size_t c = 0; c < layers.size(); c++) q.layers.push_back(c); else if (li.count(l->k[i].s)) q.layers.push_back(li[l->k[i].s]); }
          if (!q.layers.empty() || q.npth) pads.push_back(q); } } }
    string stem = file.substr(0, file.rfind('.')); rules(stem); return true; }

  void rules(const string& stem) {
    string pj = slurp(stem + ".kicad_pro"); JsP jp(pj); Js j = pj.empty() ? Js() : jp.val(); const Js& r = j["board"]["design_settings"]["rules"];
    ru.clr = r["min_clearance"].num(0); ru.w = r["min_track_width"].num(.2); ru.viaD = r["min_via_diameter"].num(.5); ru.ann = r["min_via_annular_width"].num(.1);
    ru.drill = r["min_through_hole_diameter"].num(.3); ru.h2h = r["min_hole_to_hole"].num(.25); ru.holeClr = r["min_hole_clearance"].num(.25); ru.edge = r["min_copper_edge_clearance"].num(.5);
    // Custom rules: a stricter value is applied to the whole board; a relaxation with a condition is not used.
    Sx d = parseSx(slurp(stem + ".kicad_dru")); for (auto& x : d.k) if (x.head() == "rule") for (auto& c : x.k) if (c.head() == "constraint" && c.get("min")) {
      double v = c.get("min")->num(1); const string& t = c.k[1].s; double* p = t == "clearance" ? &ru.clr : t == "hole_clearance" ? &ru.holeClr : t == "hole_to_hole" ? &ru.h2h : t == "edge_clearance" ? &ru.edge : t == "track_width" ? &ru.w : nullptr;
      if (p) *p = std::max(*p, v); }
    vector<NetClass> cs; for (auto& c : j["net_settings"]["classes"].a) { NetClass n; n.name = c["name"].s; n.clr = c["clearance"].num(-1); n.w = c["track_width"].num(-1); n.viaD = c["via_diameter"].num(-1); n.viaH = c["via_drill"].num(-1); n.prio = (int)std::min(1e9, c["priority"].num(1e9)); cs.push_back(n); }
    std::stable_sort(cs.begin(), cs.end(), [](const NetClass& a, const NetClass& b) { return a.prio < b.prio; });
    cls.resize(netName.size());
    for (size_t n = 0; n < netName.size(); n++) { NetClass e; e.clr = e.w = e.viaD = e.viaH = -1; std::set<string> mine{"Default"};
      for (auto& p : j["net_settings"]["netclass_patterns"].a) if (glob(p["pattern"].s.c_str(), netName[n].c_str())) mine.insert(p["netclass"].s);
      for (auto& kv : j["net_settings"]["netclass_assignments"].o) if (kv.first == netName[n]) { mine.insert(kv.second.s); for (auto& a : kv.second.a) mine.insert(a.s); }
      for (auto& c : cs) if (mine.count(c.name)) { if (e.clr < 0) e.clr = c.clr; if (e.w < 0) e.w = c.w; if (e.viaD < 0) e.viaD = c.viaD; if (e.viaH < 0) e.viaH = c.viaH; if (e.name.empty()) e.name = c.name; }
      if (e.clr < 0) e.clr = .2; if (e.w < 0) e.w = .2; if (e.viaD < 0) e.viaD = .6; if (e.viaH < 0) e.viaH = .3;
      e.clr = std::max(e.clr, ru.clr); e.w = std::max(e.w, ru.w); e.viaH = std::max(e.viaH, ru.drill); e.viaD = std::max({e.viaD, ru.viaD, e.viaH + 2 * ru.ann}); cls[n] = e; } }
};
