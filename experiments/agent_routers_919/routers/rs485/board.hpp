// Board model: reads .kicad_pcb and the .kicad_pro beside it, and offers exact geometry.
#pragma once
#include <algorithm>
#include <array>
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
#include <vector>
using namespace std;

struct Sx { string a; bool list = false; vector<Sx> c;
  const Sx* get(const char* k) const { for (auto& x : c) if (x.list && !x.c.empty() && x.c[0].a == k) return &x; return nullptr; }
  double num(int i) const { return i < (int)c.size() ? atof(c[i].a.c_str()) : 0; }
  const string& str(int i) const { static string e; return i < (int)c.size() ? c[i].a : e; } };

inline Sx parseSx(const string& t) {
  vector<Sx> st(1); size_t i = 0, n = t.size();
  while (i < n) { char ch = t[i];
    if (isspace((unsigned char)ch)) { i++; continue; }
    if (ch == '(') { st.emplace_back(); st.back().list = true; i++; }
    else if (ch == ')') { Sx x = move(st.back()); st.pop_back(); st.back().c.push_back(move(x)); i++; }
    else if (ch == '"') { Sx x; i++; while (i < n && t[i] != '"') { if (t[i] == '\\') i++; x.a += t[i++]; } i++; st.back().c.push_back(x); }
    else { Sx x; while (i < n && !isspace((unsigned char)t[i]) && t[i] != '(' && t[i] != ')') x.a += t[i++]; st.back().c.push_back(x); } }
  return st[0].c.at(0); }

struct Js { string s; double n = 0; char t = 0; vector<Js> a; map<string, Js> o;
  const Js* get(const string& k) const { auto i = o.find(k); return i == o.end() ? nullptr : &i->second; }
  double num(const string& k, double d) const { auto p = get(k); return p && p->t == 'n' ? p->n : d; } };
inline Js parseJs(const string& t, size_t& i) {
  auto ws = [&] { while (i < t.size() && isspace((unsigned char)t[i])) i++; };
  auto str = [&] { string r; i++; while (i < t.size() && t[i] != '"') { if (t[i] == '\\') i++; r += t[i++]; } i++; return r; };
  Js j; ws(); if (i >= t.size()) return j; char c = t[i];
  if (c == '{') { j.t = 'o'; i++; ws(); while (i < t.size() && t[i] != '}') { ws(); string k = str(); ws(); i++; j.o[k] = parseJs(t, i); ws(); if (t[i] == ',') i++; ws(); } i++; }
  else if (c == '[') { j.t = 'a'; i++; ws(); while (i < t.size() && t[i] != ']') { j.a.push_back(parseJs(t, i)); ws(); if (t[i] == ',') i++; ws(); } i++; }
  else if (c == '"') { j.t = 's'; j.s = str(); }
  else { string r; while (i < t.size() && !strchr(",]} \n\r\t", t[i])) r += t[i++]; j.t = isdigit((unsigned char)r[0]) || r[0] == '-' ? 'n' : 'b'; j.n = atof(r.c_str()); j.s = r; }
  return j; }

struct P2 { double x, y; };
inline P2 operator+(P2 a, P2 b) { return {a.x + b.x, a.y + b.y}; }
inline P2 operator-(P2 a, P2 b) { return {a.x - b.x, a.y - b.y}; }
inline P2 operator*(P2 a, double k) { return {a.x * k, a.y * k}; }
inline double dot(P2 a, P2 b) { return a.x * b.x + a.y * b.y; }
inline double crs(P2 a, P2 b) { return a.x * b.y - a.y * b.x; }
inline double len(P2 a) { return sqrt(a.x * a.x + a.y * a.y); }
inline double ptSeg(P2 p, P2 a, P2 b) { P2 d = b - a; double l = dot(d, d), t = l > 0 ? max(0., min(1., dot(p - a, d) / l)) : 0; return len(p - (a + d * t)); }
inline bool segCross(P2 a, P2 b, P2 c, P2 d) { double x = crs(b - a, c - a), y = crs(b - a, d - a), z = crs(d - c, a - c), w = crs(d - c, b - c); return x * y < 0 && z * w < 0; }
inline double segSeg(P2 a, P2 b, P2 c, P2 d) { if (segCross(a, b, c, d)) return 0; return min(min(ptSeg(a, c, d), ptSeg(b, c, d)), min(ptSeg(c, a, b), ptSeg(d, a, b))); }

// A pad is a box with rounded corners: inner half size (hx,hy) plus radius r. Covers rect, roundrect, circle, oval.
struct Pad { P2 p; double hx, hy, r, c, s; int layers; double drill; int net; double clr; bool tht;
  P2 loc(P2 q) const { P2 d = q - p; return {d.x * c - d.y * s, d.x * s + d.y * c}; }
  P2 glob(P2 l) const { return {p.x + l.x * c + l.y * s, p.y - l.x * s + l.y * c}; }
  double sd(P2 q) const { P2 l = loc(q); double ax = fabs(l.x) - hx, ay = fabs(l.y) - hy; double o = hypot(max(ax, 0.), max(ay, 0.)); return o + min(max(ax, ay), 0.) - r; }
  double minHalf() const { return min(hx, hy) + r; }
  double rad() const { return hypot(hx, hy) + r; }
  double seg(P2 a, P2 b) const { a = loc(a); b = loc(b); if (inBox(a) || inBox(b)) return -r;
    P2 k[4] = {{-hx, -hy}, {hx, -hy}, {hx, hy}, {-hx, hy}}; double m = 1e9;
    for (int i = 0; i < 4; i++) m = min(m, segSeg(a, b, k[i], k[(i + 1) & 3])); return m - r; }
  bool inBox(P2 l) const { return fabs(l.x) <= hx && fabs(l.y) <= hy; }
  // nearest point to q lying at least `dep` inside the pad
  P2 nearest(P2 q, double dep) const { P2 l = loc(q); double ex = hx + r - dep, ey = hy + r - dep, cr = max(0., r - dep), ix = max(0., ex - cr), iy = max(0., ey - cr);
    P2 k = {max(-ix, min(ix, l.x)), max(-iy, min(iy, l.y))}; P2 d = l - k; double L = len(d); if (L > cr) d = d * (L > 0 ? cr / L : 0); return glob(k + d); } };

struct Cls { double w, clr, vd, vh; bool operator<(const Cls& o) const { return tie(w, clr, vd, vh) < tie(o.w, o.clr, o.vd, o.vh); } };
struct Net { string name; int cls = -1; vector<int> pads; };
struct Zone { int net, layer; double clr, minth; vector<P2> poly; };

inline bool inPoly(const vector<P2>& v, P2 q) { bool in = false; for (size_t i = 0, j = v.size() - 1; i < v.size(); j = i++) if ((v[i].y > q.y) != (v[j].y > q.y) && q.x < (v[j].x - v[i].x) * (q.y - v[i].y) / (v[j].y - v[i].y) + v[i].x) in = !in; return in; }
inline double polyDist(const vector<P2>& v, P2 q) { double m = 1e9; for (size_t i = 0, j = v.size() - 1; i < v.size(); j = i++) m = min(m, ptSeg(q, v[i], v[j])); return m; }

inline bool wild(const char* p, const char* s) { if (!*p) return !*s; if (*p == '*') return wild(p + 1, s) || (*s && wild(p, s + 1)); return *s && (*p == '?' || *p == *s) && wild(p + 1, s + 1); }

struct Board { string text; vector<Pad> pads; vector<Net> nets; vector<Cls> cls; vector<Zone> zones; vector<pair<P2, P2>> edge; P2 lo{1e9, 1e9}, hi{-1e9, -1e9};
  double edgeClr = 0.5, holeHole = 0.25, holeClr = 0.25, minW = 0.1;
  bool inside(P2 q) const { bool in = false; for (auto& e : edge) if ((e.first.y > q.y) != (e.second.y > q.y) && q.x < (e.second.x - e.first.x) * (q.y - e.first.y) / (e.second.y - e.first.y) + e.first.x) in = !in; return in; }
  double edgeDist(P2 a, P2 b) const { double m = 1e9; for (auto& e : edge) m = min(m, segSeg(a, b, e.first, e.second)); return m; }
  double clear(int a, int b) const { return max(cls[a].clr, cls[b].clr); }
  // copper gap a hole needs from the via of class k: whichever of copper clearance or hole rule is larger, as centre distance to foreign copper
  double viaReach(int k, double clr) const { return max(cls[k].vd / 2 + clr, cls[k].vh / 2 + holeClr); }
  void load(const string& path) {
    { ifstream f(path); stringstream s; s << f.rdbuf(); text = s.str(); }
    Sx b = parseSx(text); int maxNet = 0;
    for (auto& x : b.c) if (x.list && x.c[0].a == "net") maxNet = max(maxNet, atoi(x.str(1).c_str()));
    nets.resize(maxNet + 1); map<string, int> byName;
    for (auto& x : b.c) if (x.list && x.c[0].a == "net") { int i = atoi(x.str(1).c_str()); nets[i].name = x.str(2); byName[x.str(2)] = i; }
    auto netOf = [&](const Sx* n) { if (!n) return 0; if (n->c.size() > 2) return atoi(n->str(1).c_str()); auto i = byName.find(n->str(1)); return i != byName.end() ? i->second : atoi(n->str(1).c_str()); };
    auto addEdge = [&](P2 p, P2 q) { edge.push_back({p, q}); for (P2 v : {p, q}) { lo.x = min(lo.x, v.x); lo.y = min(lo.y, v.y); hi.x = max(hi.x, v.x); hi.y = max(hi.y, v.y); } };
    for (auto& x : b.c) { if (!x.list) continue; const string& k = x.c[0].a; auto la = x.get("layer");
      if ((k == "gr_rect" || k == "gr_line") && la && la->str(1) == "Edge.Cuts") { P2 s{x.get("start")->num(1), x.get("start")->num(2)}, e{x.get("end")->num(1), x.get("end")->num(2)};
        if (k == "gr_line") addEdge(s, e); else { addEdge(s, {e.x, s.y}); addEdge({e.x, s.y}, e); addEdge(e, {s.x, e.y}); addEdge({s.x, e.y}, s); } }
      if (k == "gr_poly" && la && la->str(1) == "Edge.Cuts") { auto& p = x.get("pts")->c; for (size_t i = 1; i < p.size(); i++) { auto& q = p[i + 1 < p.size() ? i + 1 : 1]; addEdge({p[i].num(1), p[i].num(2)}, {q.num(1), q.num(2)}); } }
      if (k == "zone" && la) { Zone z; z.net = netOf(x.get("net")); z.layer = la->str(1) == "F.Cu" ? 0 : la->str(1) == "B.Cu" ? 1 : -1; z.clr = 0; if (auto c = x.get("connect_pads")) if (auto d = c->get("clearance")) z.clr = d->num(1);
        z.minth = x.get("min_thickness") ? x.get("min_thickness")->num(1) : 0.25; if (auto p = x.get("polygon")) for (auto& v : p->get("pts")->c) if (v.list) z.poly.push_back({v.num(1), v.num(2)});
        if (z.layer >= 0 && z.net > 0 && !x.get("keepout")) zones.push_back(z); }
      if (k == "footprint") { auto at = x.get("at"); double fr = at->num(3) * M_PI / 180, fx = at->num(1), fy = at->num(2);
        for (auto& p : x.c) if (p.list && p.c[0].a == "pad") { Pad q; auto a = p.get("at"), sz = p.get("size"); double px = a->num(1), py = a->num(2);
          q.p = {fx + px * cos(fr) + py * sin(fr), fy - px * sin(fr) + py * cos(fr)}; double t = a->num(3) * M_PI / 180; q.c = cos(t); q.s = sin(t);
          double w = sz->num(1) / 2, h = sz->num(2) / 2, m = min(w, h); const string& sh = p.str(3); q.r = sh == "circle" || sh == "oval" ? m : sh == "roundrect" ? (p.get("roundrect_rratio") ? p.get("roundrect_rratio")->num(1) : .25) * 2 * m : 0; q.r = min(q.r, m);
          q.hx = w - q.r; q.hy = h - q.r; q.layers = 0; if (auto l = p.get("layers")) for (auto& s : l->c) { if (s.a == "F.Cu" || s.a == "*.Cu") q.layers |= 1; if (s.a == "B.Cu" || s.a == "*.Cu") q.layers |= 2; }
          q.drill = 0; if (auto d = p.get("drill")) for (auto& v : d->c) q.drill = max(q.drill, atof(v.a.c_str()));
          q.tht = q.drill > 0; q.net = netOf(p.get("net")); q.clr = p.get("clearance") ? p.get("clearance")->num(1) : 0;
          if (q.layers) { if (q.net > 0) nets[q.net].pads.push_back(pads.size()); else q.net = -1; pads.push_back(q); } } } }
    rules(path.substr(0, path.rfind('.')) + ".kicad_pro"); }
  void rules(const string& pro) {
    ifstream f(pro); stringstream s; s << f.rdbuf(); string t = s.str(); size_t i = 0; Js j = parseJs(t, i); map<string, pair<double, Cls>> c; c["Default"] = {1e18, {0.2, 0.2, 0.6, 0.3}};
    double minClr = 0;
    if (auto b = j.get("board")) if (auto d = b->get("design_settings")) if (auto r = d->get("rules")) { edgeClr = r->num("min_copper_edge_clearance", .5); holeHole = r->num("min_hole_to_hole", .25); holeClr = r->num("min_hole_clearance", .25); minW = r->num("min_track_width", .1); minClr = r->num("min_clearance", 0); }
    auto ns = j.get("net_settings");
    if (ns) if (auto a = ns->get("classes")) for (auto& k : a->a) { Cls q{k.num("track_width", .2), max(minClr, k.num("clearance", .2)), k.num("via_diameter", .6), k.num("via_drill", .3)}; c[k.get("name")->s] = {k.num("priority", 0), q}; }
    for (auto& n : nets) { pair<double, Cls> best = c["Default"]; auto use = [&](const string& nm) { auto k = c.find(nm); if (k != c.end() && k->second.first < best.first) best = k->second; };
      if (ns) { if (auto a = ns->get("netclass_patterns")) for (auto& k : a->a) if (wild(k.get("pattern")->s.c_str(), n.name.c_str())) use(k.get("netclass")->s);
        if (auto a = ns->get("netclass_assignments")) if (auto m = a->get(n.name)) { if (m->t == 's') use(m->s); for (auto& e : m->a) use(e.s); } }
      setCls(n, best.second); } }
  void setCls(Net& n, Cls q) { size_t k = 0; while (k < cls.size() && (cls[k] < q || q < cls[k])) k++; if (k == cls.size()) cls.push_back(q); n.cls = k; }
};
