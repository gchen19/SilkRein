// Board reader: s-expressions, pads, pours, net classes, minimum rules.
#pragma once
#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <functional>
#include <map>
#include <random>
#include <set>
#include <sstream>
#include <string>
#include <unordered_map>
#include <vector>
using std::string; using std::vector;

struct SX { string a; bool list = false; vector<SX> c;
  const SX* get(const char* k) const { for (auto& x : c) if (x.list && !x.c.empty() && !x.c[0].list && x.c[0].a == k) return &x; return nullptr; }
  vector<const SX*> all(const char* k) const { vector<const SX*> r; for (auto& x : c) if (x.list && !x.c.empty() && !x.c[0].list && x.c[0].a == k) r.push_back(&x); return r; }
  const string& s(size_t i) const { static string e; return i < c.size() ? c[i].a : e; }
  double d(size_t i) const { return i < c.size() ? atof(c[i].a.c_str()) : 0; } };

inline SX parseSX(const string& t) {
  vector<SX> st(1); st[0].list = true; size_t i = 0, n = t.size();
  while (i < n) { char ch = t[i];
    if (ch == '(') { st.emplace_back(); st.back().list = true; i++; }
    else if (ch == ')') { SX x = std::move(st.back()); st.pop_back(); st.back().c.push_back(std::move(x)); i++; }
    else if (ch == '"') { SX x; i++; while (i < n && t[i] != '"') { if (t[i] == '\\') i++; x.a += t[i++]; } i++; st.back().c.push_back(std::move(x)); }
    else if (isspace((unsigned char)ch)) i++;
    else { SX x; while (i < n && !isspace((unsigned char)t[i]) && t[i] != '(' && t[i] != ')') x.a += t[i++]; st.back().c.push_back(std::move(x)); } }
  return st[0].c.at(0); }

// Minimal JSON for the project file, stored in the same tree: objects are lists of (key value) lists.
struct JS { char k = 0; string s; double n = 0; vector<JS> a; vector<std::pair<string, JS>> o;
  const JS* get(const string& q) const { for (auto& p : o) if (p.first == q) return &p.second; return nullptr; }
  double num(const string& q, double def) const { auto* p = get(q); return p && p->k == 'n' ? p->n : def; } };
struct JP { const string& t; size_t i = 0;
  void ws() { while (i < t.size() && isspace((unsigned char)t[i])) i++; }
  string str() { string r; i++; while (i < t.size() && t[i] != '"') { if (t[i] == '\\') i++; r += t[i++]; } i++; return r; }
  JS val() { ws(); JS v; if (i >= t.size()) return v;
    if (t[i] == '{') { v.k = 'o'; i++; ws(); while (t[i] != '}') { ws(); string k = str(); ws(); i++; v.o.emplace_back(k, val()); ws(); if (t[i] == ',') i++; ws(); } i++; }
    else if (t[i] == '[') { v.k = 'a'; i++; ws(); while (t[i] != ']') { v.a.push_back(val()); ws(); if (t[i] == ',') i++; ws(); } i++; }
    else if (t[i] == '"') { v.k = 's'; v.s = str(); }
    else { string w; while (i < t.size() && !strchr(",]} \n\r\t", t[i])) w += t[i++]; if (w == "true" || w == "false" || w == "null") { v.k = w[0]; } else { v.k = 'n'; v.n = atof(w.c_str()); } }
    return v; } };

struct Shape { double x, y, hx, hy, r, rot; };          // rounded rectangle, rot in degrees (KiCad sense, y down)
struct Hole { double x1, y1, x2, y2, r; };             // capsule
struct Pad { int net; bool on[2]; Shape s; bool th = false, npth = false; Hole hole; };
struct Cls { string name; double clr = .2, w = .2, vd = .6, vh = .3; int prio = 1 << 30; };
struct Pour { int net, layer; vector<std::pair<double, double>> poly; double clr, minw; };
struct Board { string text; int nets = 0; vector<string> netName; vector<Pad> pads; vector<Pour> pours; vector<Cls> cls; vector<int> netCls;
  double x0 = 1e9, y0 = 1e9, x1 = -1e9, y1 = -1e9; double minClr = 0, minW = .1, holeClr = .25, hole2hole = .25, edgeClr = .5; };

inline string slurp(const string& p) { std::ifstream f(p, std::ios::binary); std::stringstream s; s << f.rdbuf(); return s.str(); }
inline bool globm(const char* p, const char* s) { if (!*p) return !*s; if (*p == '*') return globm(p + 1, s) || (*s && globm(p, s + 1)); return *s && (*p == '?' || *p == *s) && globm(p + 1, s + 1); }

inline Board readBoard(const string& path) {
  Board b; b.text = slurp(path); SX r = parseSX(b.text);
  for (auto* n : r.all("net")) { int id = atoi(n->s(1).c_str()); if (id >= (int)b.netName.size()) b.netName.resize(id + 1); b.netName[id] = n->s(2); }
  b.nets = b.netName.size();
  auto ext = [&](double x, double y) { b.x0 = std::min(b.x0, x); b.x1 = std::max(b.x1, x); b.y0 = std::min(b.y0, y); b.y1 = std::max(b.y1, y); };
  for (const char* k : {"gr_rect", "gr_line", "gr_arc"}) for (auto* g : r.all(k)) if (g->get("layer") && g->get("layer")->s(1) == "Edge.Cuts") { ext(g->get("start")->d(1), g->get("start")->d(2)); ext(g->get("end")->d(1), g->get("end")->d(2)); }
  auto layIn = [](const SX* l, int L) { for (size_t i = 1; i < l->c.size(); i++) { auto& s = l->c[i].a; if (s == "*.Cu" || s == (L ? "B.Cu" : "F.Cu") || s == "F&B.Cu") return true; } return false; };
  for (auto* f : r.all("footprint")) { auto* at = f->get("at"); double fx = at->d(1), fy = at->d(2), fr = at->d(3) * M_PI / 180;
    for (auto* p : f->all("pad")) { Pad q; auto* a = p->get("at"); double px = a->d(1), py = a->d(2), rot = a->d(3); auto* sz = p->get("size"); auto* ls = p->get("layers"); auto* nt = p->get("net");
      q.on[0] = layIn(ls, 0); q.on[1] = layIn(ls, 1); if (!q.on[0] && !q.on[1]) continue;
      q.net = nt ? atoi(nt->s(1).c_str()) : 0; q.npth = p->s(2) == "np_thru_hole"; q.th = q.npth || p->s(2) == "thru_hole";
      double x = fx + px * cos(fr) + py * sin(fr), y = fy - px * sin(fr) + py * cos(fr); double hx = sz->d(1) / 2, hy = sz->d(2) / 2, rr = 0; string sh = p->s(3);
      if (sh == "circle" || sh == "oval") rr = std::min(hx, hy); else if (sh == "roundrect") rr = 2 * std::min(hx, hy) * (p->get("roundrect_rratio") ? p->get("roundrect_rratio")->d(1) : .25);
      q.s = {x, y, hx, hy, rr, rot};
      if (q.th) { auto* d = p->get("drill"); double dx, dy; if (d->s(1) == "oval") { dx = d->d(2); dy = d->d(3); } else dx = dy = d->d(1);
        double R = std::min(dx, dy) / 2, ex = dx / 2 - R, ey = dy / 2 - R, t = rot * M_PI / 180; double ux = ex * cos(t) + ey * sin(t), uy = -ex * sin(t) + ey * cos(t); q.hole = {x - ux, y - uy, x + ux, y + uy, R}; }
      b.pads.push_back(q); } }
  for (auto* z : r.all("zone")) { Pour p; p.net = atoi(z->get("net")->s(1).c_str()); if (!p.net || !z->get("layer")) continue; string l = z->get("layer")->s(1); if (l != "F.Cu" && l != "B.Cu") continue; p.layer = l == "B.Cu";
    p.clr = z->get("connect_pads") && z->get("connect_pads")->get("clearance") ? z->get("connect_pads")->get("clearance")->d(1) : .2; p.minw = z->get("min_thickness") ? z->get("min_thickness")->d(1) : .25;
    for (auto* xy : z->get("polygon")->get("pts")->all("xy")) p.poly.push_back({xy->d(1), xy->d(2)}); b.pours.push_back(p); }
  string pro = path.substr(0, path.rfind('.')) + ".kicad_pro", jt = slurp(pro); b.netCls.assign(b.nets, 0); b.cls.push_back({"Default"});
  if (!jt.empty()) { JP jp{jt}; JS j = jp.val();
    if (auto* bd = j.get("board")) if (auto* ds = bd->get("design_settings")) if (auto* ru = ds->get("rules")) { b.minClr = ru->num("min_clearance", 0); b.minW = ru->num("min_track_width", .1); b.holeClr = ru->num("min_hole_clearance", .25); b.hole2hole = ru->num("min_hole_to_hole", .25); b.edgeClr = ru->num("min_copper_edge_clearance", .5); }
    if (auto* ns = j.get("net_settings")) { if (auto* cs = ns->get("classes")) for (auto& c : cs->a) { Cls k; k.name = c.get("name")->s; k.clr = std::max(b.minClr, c.num("clearance", .2)); k.w = c.num("track_width", .2); k.vd = c.num("via_diameter", .6); k.vh = c.num("via_drill", .3); k.prio = (int)c.num("priority", 1e9); if (k.name == "Default") b.cls[0] = k; else b.cls.push_back(k); }
      auto assign = [&](const string& pat, const string& cn) { for (int n = 1; n < b.nets; n++) if (globm(pat.c_str(), b.netName[n].c_str())) for (size_t c = 0; c < b.cls.size(); c++) if (b.cls[c].name == cn && (b.netCls[n] == 0 || b.cls[c].prio < b.cls[b.netCls[n]].prio)) b.netCls[n] = c; };
      if (auto* pt = ns->get("netclass_patterns")) for (auto& p : pt->a) assign(p.get("pattern")->s, p.get("netclass")->s);
      if (auto* as = ns->get("netclass_assignments")) for (auto& p : as->o) for (auto& c : p.second.a) assign(p.first, c.s); } }
  return b; }
