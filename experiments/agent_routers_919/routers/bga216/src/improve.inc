  static double len2(double x, double y) { return sqrt(x * x + y * y); }
  // ---- improvement: take some connections out, put them back over others at a price, move the others out of the way ----
  static double segDist(const Seg& a, const Seg& c) {
    auto pt = [](double px, double py, const Seg& s) { double dx = s.x2 - s.x1, dy = s.y2 - s.y1, l = dx * dx + dy * dy, t = l > 0 ? std::clamp(((px - s.x1) * dx + (py - s.y1) * dy) / l, 0., 1.) : 0; return len2(px - s.x1 - t * dx, py - s.y1 - t * dy); };
    auto cr = [](double ax, double ay, double bx, double by, double cx, double cy) { return (bx - ax) * (cy - ay) - (by - ay) * (cx - ax); };
    double d1 = cr(a.x1, a.y1, a.x2, a.y2, c.x1, c.y1), d2 = cr(a.x1, a.y1, a.x2, a.y2, c.x2, c.y2), d3 = cr(c.x1, c.y1, c.x2, c.y2, a.x1, a.y1), d4 = cr(c.x1, c.y1, c.x2, c.y2, a.x2, a.y2);
    if (((d1 > 0 && d2 < 0) || (d1 < 0 && d2 > 0)) && ((d3 > 0 && d4 < 0) || (d3 < 0 && d4 > 0))) return 0;
    return std::min({pt(a.x1, a.y1, c), pt(a.x2, a.y2, c), pt(c.x1, c.y1, a), pt(c.x2, c.y2, a)}); }
  bool clash(int n, const Path& p, int m, const Path& q) {
    const VM &vn = vm[via[n]], &vq = vm[via[m]]; auto P = [&](int c, int l) { return Seg{X(c), Y(c), X(c), Y(c), l, 0}; }; const double e = 1e-5;
    for (auto& a : p.segs) { const TM& t = tm[a.tm]; for (auto& c : q.segs) if (a.l == c.l && segDist(a, c) < t.w / 2 + tm[c.tm].w / 2 + std::max(t.clr, tm[c.tm].clr) - e) return true; for (int c : q.vias) if (segDist(a, P(c, 0)) < viaR(vq, t) - e) return true; }
    for (int v : p.vias) { for (auto& c : q.segs) if (segDist(c, P(v, 0)) < viaR(vn, tm[c.tm]) - e) return true; for (int c : q.vias) if (len2(X(v) - X(c), Y(v) - Y(c)) < viaV(vn, vq) - e) return true; }
    return false; }
  vector<std::pair<int, int>> clashes(int n, const Path& p) {   // all paths of other nets that p comes too close to
    vector<std::pair<int, int>> r; const double g = 1.5; for (int m : routable) if (m != n) for (size_t j = 0; j < paths[m].size(); j++) { auto& q = paths[m][j]; if (p.bb[0] > q.bb[2] + g || q.bb[0] > p.bb[2] + g || p.bb[1] > q.bb[3] + g || q.bb[1] > p.bb[3] + g) continue; if (clash(n, p, m, q)) r.push_back({m, j}); }
    return r; }
  struct Undo { int n; vector<Path> old; }; vector<Undo> undo; vector<int> openN; vector<long> costN;
  void keep(int n) { for (auto& u : undo) if (u.n == n) return; undo.push_back({n, paths[n]}); }
  // remove the connection that path i belongs to (for a plane net: only the piece hanging on the same via)
  long rip(int n, int i) { keep(n); long c = 0; if (isPlane[n]) { components(n); int k = paths[n][i].comp; vector<Path> r; for (auto& p : paths[n]) if (p.comp == k) c += p.cost, stamp(n, p, -1); else r.push_back(std::move(p)); paths[n].swap(r); } else { stampNet(n, -1); for (auto& p : paths[n]) c += p.cost; paths[n].clear(); } return c; }
  void refresh(int n) { openN[n] = openCount(n); long c = 0; for (auto& p : paths[n]) c += p.cost; costN[n] = c + OPEN * openN[n]; }

  int openTries = 0; size_t openSeen = 0;   // an open net that keeps failing is tried less and less often
  bool warm = false; vector<std::pair<int, bool>> contested;
  bool move(double T) {
    auto rnd = [&]() { return rng() / 4294967296.; }; undo.clear(); contested.clear(); bool seedOpen = false; vector<int> pend; auto want = [&](int n) { if (std::find(pend.begin(), pend.end(), n) == pend.end()) pend.push_back(n); };
    long out = 0, in = 0; vector<int> opens; for (int n : routable) if (openN[n]) opens.push_back(n);
    if (opens.size() != openSeen) openSeen = opens.size(), openTries = 0;
    // seed: an open net if there is one, else a random connection; then up to k more near a point of it
    double sx, sy; int n0; if (!opens.empty() && rnd() < std::max(.08, .7 * pow(.98, openTries))) { openTries++; seedOpen = true; n0 = opens[rng() % opens.size()]; keep(n0); want(n0); out += OPEN * openN[n0]; auto& t = terms[n0][rng() % terms[n0].size()]; sx = b.pads[t.pad].x; sy = b.pads[t.pad].y; if (!isPlane[n0] && !paths[n0].empty() && rnd() < .5) out += rip(n0, 0); }
    else { do n0 = routable[rng() % routable.size()]; while (paths[n0].empty() || (isPlane[n0] && rnd() < .3)); int i = rng() % paths[n0].size(); auto& p = paths[n0][i]; int k = p.key[rng() % p.key.size()]; if (!p.vias.empty() && rnd() < .5) k = p.vias[rng() % p.vias.size()]; sx = X(k); sy = Y(k); out += rip(n0, i); want(n0); }
    int more = rnd() < .45 ? 0 : 1 + rng() % 4; double rad = .8 + 3 * rnd() * rnd();
    if (more) { vector<std::pair<int, int>> near; Seg s{sx, sy, sx, sy, 0, 0}; for (int n : routable) for (size_t i = 0; i < paths[n].size(); i++) { bool hit = false; for (auto& g : paths[n][i].segs) if (segDist(g, s) < rad) { hit = true; break; } for (int c : paths[n][i].vias) hit |= len2(X(c) - sx, Y(c) - sy) < rad; if (hit) { near.push_back({n, i}); if (!isPlane[n]) break; } }
      for (int q = 0; q < more && !near.empty(); q++) { int z = rng() % near.size(); auto [n, i] = near[z]; near.erase(near.begin() + z); for (auto& e : near) if (e.first == n && isPlane[n]) e.second = -1; near.erase(std::remove_if(near.begin(), near.end(), [](auto& e) { return e.second < 0; }), near.end()); if (!isPlane[n] || paths[n].size() > (size_t)i) { out += rip(n, i); want(n); } } }
    static const double PF[5] = {1, 2, 4, 8, 16}; pf = PF[rng() % (seedOpen ? 3 : 5)]; bool soft = rnd() < .8; int budget = soft ? 3 + rng() % (seedOpen ? 30 : 10) : 0; const float bump = pf * .5f; bool good = true; const long thr = (long)(-T * log(std::max(1e-9, 1 - rnd()))); auto todo = [&]() { long s = 0; for (int n : pend) if (!isPlane[n]) s += lower[n]; return s; }; const double weight = 1 + (rng() % 4) / 16. + (seedOpen ? .25 : 0);
    while (!pend.empty()) { int z = rng() % pend.size(); int n = pend[z]; pend.erase(pend.begin() + z); hard = budget <= 0; hw = weight; popCap = !opens.empty() && std::find(opens.begin(), opens.end(), n) != opens.end() ? 400000 : 100000; maxCost = (int)std::min(100000000L, out - in + thr - todo()); vector<Path> add; bool ok = complete(n, &add); for (auto& p : add) in += p.cost; if (!ok) { in += OPEN * std::max(1, openCount(n)); }
      if (in + todo() > out + thr) { good = false; break; }
      if (!hard) { size_t c0 = contested.size(); stampNet(n, -1); for (auto& p : add) { for (size_t i = 0; i < p.key.size(); i++) if (tc[p.neck[i] ? neck[n] : wide[n]][p.key[i]].n) contested.push_back({p.key[i], false}); for (int c : p.vias) if (vc[via[n]][c].n) contested.push_back({c, true}); } stampNet(n, 1);
        for (size_t i = c0; i < contested.size(); i++) (contested[i].second ? vhist : hist)[contested[i].first] += bump; }   // the same place costs more next time in this chain
      if (!hard) for (auto& p : add) while (true) { auto c = clashes(n, p); if (c.empty()) break; out += rip(c[0].first, c[0].second); want(c[0].first); budget--; } }
    long d = 0; if (good) { vector<std::pair<int, long>> old; for (auto& u : undo) { long c = costN[u.n]; int o = openN[u.n]; refresh(u.n); d += costN[u.n] - c; old.push_back({o, c}); } good = d <= thr; if (!good) for (size_t i = 0; i < undo.size(); i++) openN[undo[i].n] = old[i].first, costN[undo[i].n] = old[i].second; }
    for (auto& [k, isVia] : contested) (isVia ? vhist : hist)[k] -= bump;
    // a failed attempt to close an open net makes the contested cells dearer, so that the next attempt tries elsewhere
    if (!good && seedOpen) for (auto& [k, isVia] : contested) { if (isVia) vhist[k] = std::min(vhist[k] + .1f, 3.f); else hist[k] = std::min(hist[k] + .3f, 5.f); warm = true; }
    if (good && opens.empty() && warm) { warm = false; std::fill(hist.begin(), hist.end(), 0.f); std::fill(vhist.begin(), vhist.end(), 0.f); }
    if (!good) for (auto& u : undo) { stampNet(u.n, -1); paths[u.n].swap(u.old); stampNet(u.n, 1); }
    return good && !undo.empty(); }

  void improve(double until, double T0, double T1, const string& file) {
    std::fill(hist.begin(), hist.end(), 0.f); std::fill(vhist.begin(), vhist.end(), 0.f); openN.assign(b.netName.size(), 0); costN = vector<long>(b.netName.size(), 0); for (int n : routable) refresh(n);
    auto sum = [&]() { long s = 0; for (int n : routable) s += costN[n]; return s; }; long best = sum(), cur = best; auto keepBest = paths; double t1 = now(), last = t1, saved = t1; long tries = 0, acc = 0; bool dirty = false;
    while (now() < until) { double f = (now() - t1) / std::max(1., until - t1), T = T0 * pow(T1 / T0, f); tries++; if (move(T)) { acc++; cur = sum(); if (cur < best) best = cur, keepBest = paths, dirty = true; }
      if (now() - last > 10) { last = now(); int o = 0, v = 0; for (int n : routable) { o += openN[n]; for (auto& p : paths[n]) v += p.vias.size(); } fprintf(stderr, "  %.0f s: T %.1f, now %ld (open %d, vias %d), best %ld, %ld moves, %ld kept, %ld searches\n", now(), T, cur, o, v, best, tries, acc, searches);
        if (dirty && now() - saved > 30) { auto c = paths; paths = keepBest; write(file); paths = c; saved = now(); dirty = false; } } }
    for (int n : routable) stampNet(n, -1); paths = keepBest; for (int n : routable) stampNet(n, 1); }
