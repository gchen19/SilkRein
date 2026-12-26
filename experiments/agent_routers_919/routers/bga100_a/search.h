// The improvement loop (included inside Router).
void logLine(const char* tag, double t0) { int v, o; double mm; stats(v, mm, o); fprintf(stderr, "%7.1fs %-8s open %d  vias %d  track %.2f mm  cost %.2f  (%ld searches, %ld kpop, cpu %.1f)\n", nowS() - t0, tag, o, v, mm, total(), searches, popped / 1000, clock() / 1e6); }

long lastEarly = 0; bool slackHit() { bool b = early != lastEarly; lastEarly = early; return b; }
vector<double> alone;   // cost of each net with the board to itself: a reference for how much it now detours
int pickNet() {
  if (rng.u() < .35) return work[rng.i((int)work.size())];
  double s = 0; vector<double> w; for (int n : work) { double k = std::clamp(cost(n) - alone[n], 0.0, 40.0) + 0.3; w.push_back(k); s += k; }
  double r = rng.u() * s; for (size_t i = 0; i < w.size(); i++) if ((r -= w[i]) <= 0) return work[i];
  return work.back();
}
bool anyOpen() { for (int n : work) if (R[n].open) return true; return false; }
void ripMove() {
  // one of: a chain, a via, a whole net, everything in a small window
  int n = pickNet(); double u = rng.u();
  if (u < .3) { vector<int> op; for (int o : work) if (R[o].open) op.push_back(o); if (!op.empty()) { push(op[rng.i((int)op.size())]); return; } u = rng.u(); }
  if (u < 0.40) { if (R[n].e.empty()) return; touch(n); int e = rng.i((int)R[n].e.size()); ripChain(n, e); push(n); return; }
  if (u < 0.60) { vector<int> v; if (R[n].e.empty() && R[n].n.empty()) return; for (size_t i = 0; i < R[n].n.size(); i++) if (R[n].n[i].alive && R[n].n[i].via) v.push_back((int)i); if (v.empty()) return; touch(n); delNode(n, v[rng.i((int)v.size())]); push(n); return; }
  if (u < 0.75 && B.nets[n].pads.size() > 6) { touch(n); for (int k = 2 + rng.i(4); k--;) { int a = R[n].e.empty() ? -1 : rng.i((int)R[n].e.size()); int v = R[n].n.empty() ? -1 : rng.i((int)R[n].n.size()); if (a >= 0 && (v < 0 || !R[n].n[v].via || !R[n].n[v].alive)) ripChain(n, a); else if (v >= 0 && R[n].n[v].alive) delNode(n, v); } push(n); return; }
  if (u < 0.75) { touch(n); while (R[n].e.size() && [&] { for (size_t i = 0; i < R[n].n.size(); i++) if (R[n].n[i].alive) { delNode(n, (int)i); return true; } return false; }()) {} for (size_t i = 0; i < R[n].n.size(); i++) if (R[n].n[i].alive) delNode(n, (int)i); push(n); return; }
  const Pad& p = B.pads[B.nets[n].pads[rng.i((int)B.nets[n].pads.size())]]; double rad = 0.6 + 4.5 * rng.u() * rng.u(); P c = p.s.c + P{rng.u() - .5, rng.u() - .5} * 3;
  int budget = 2 + rng.i(5); vector<int> ord = work; for (size_t i = ord.size(); i > 1; i--) std::swap(ord[i - 1], ord[rng.i((int)i)]);
  for (int o : ord) { vector<int> hit, hv; for (size_t e = 0; e < R[o].e.size(); e++) if (R[o].e[e].alive && len(closestOnSeg(c, R[o].n[R[o].e[e].a].p, R[o].n[R[o].e[e].b].p) - c) < rad) hit.push_back((int)e); for (size_t i = 0; i < R[o].n.size(); i++) if (R[o].n[i].alive && R[o].n[i].via && dist(R[o].n[i].p, c) < rad) hv.push_back((int)i);
    if (hit.empty() && hv.empty()) continue; touch(o); for (int e : hit) ripChain(o, e); for (int i : hv) delNode(o, i); push(o); if (--budget <= 0) break; }
}

struct Sol { double c = 1e18; vector<Route> r; };
Sol best; double tStart = 0, lastLog = 0, lastWrite = 0; long its = 0, accs = 0; string outPath;
void load(const vector<Route>& r) { for (int n : work) unindex(n); R = r; for (int n : work) reindex(n); }
void relaxAll(int rounds) { for (int s = 0; s < rounds; s++) { double g0 = 0; for (int n : work) { g0 += relax(n, 5); compact(n); } if (g0 < 0.05) break; } }
void keep(Sol& s, double c) { s.c = c; s.r = R; if (c < best.c) { best = s; if (nowS() - lastWrite > 10) { lastWrite = nowS(); write(outPath, best.r); } } }

// Large-neighbourhood search: rip a part, reconnect at randomised prices, relax, accept by annealed cost.
Sol anneal(double end, double T0, double T1) {
  double s0 = nowS(), cur = total(); Sol loc; if (planesOk()) keep(loc, cur); long acc = 0;
  while (true) { double t = nowS(); if (t > end) break; double temp = T0 * std::pow(T1 / T0, (t - s0) / std::max(1e-9, end - s0)); its++;
    if (t - lastLog > 30) { lastLog = t; char b[99]; snprintf(b, sizeof b, "T %.2f it %ld local %.2f best %.2f", temp, its, loc.c, best.c); logLine(b, tStart); }
    ripMove(); if (dirty.empty()) { saved.clear(); continue; }
    Tune u; u.pen = rng.u() < .3 ? 1e9 : 0.5 * std::pow(20.0, rng.u()); u.viaMul = 0.35 + 1.1 * rng.u(); if (rng.u() < .4) u.layMul[rng.i(L)] = 1 + .5 * rng.u();
    bool ok = connectAll(u, anyOpen() ? 20 : 8, 1.4, 6 * temp + 4);
    if (!ok && slackHit()) { rollback(); continue; }
    if (!ok) { bool had = false; for (auto& s : saved) had |= s.second.open > 0; if (!had) { rollback(); continue; } }
    double neu = 0, old = 0; for (auto& s : saved) relax(s.first, 6);
    for (auto& s : saved) { neu += cost(s.first); old += costOf(s.first, s.second); }
    double d = neu - old; if (d > 0 && rng.u() >= std::exp(-d / temp)) { rollback(); continue; }
    for (auto& s : saved) compact(s.first); saved.clear(); cur += d; accs++;
    if (++acc % 20 == 0) { for (int n : work) { relax(n, 2); compact(n); } cur = total(); }
    if (cur < loc.c - 1e-3 && planesOk()) keep(loc, cur);
  }
  return loc;
}

void clearAll() { for (int n : work) { unindex(n); R[n] = Route(); } }
void routeAll() { Tune a; a.pen = 0.7 + rng.u(); a.viaMul = .6 + .6 * rng.u(); for (int n : work) push(n); connectAll(a, 400, 1.02); saved.clear(); slackHit(); relaxAll(10); }
// kick: rip several whole nets that detour, or a wide window, and reconnect them in random order
void kick() {
  int k = 2 + rng.i(6); for (int i = 0; i < k; i++) { int n = pickNet(); if (B.nets[n].pads.size() > 12) continue; for (size_t v = 0; v < R[n].n.size(); v++) if (R[n].n[v].alive) delNode(n, (int)v); push(n); }
  if (dirty.empty()) return; Tune a; a.pen = 0.3 + 3 * rng.u() * rng.u(); a.viaMul = .5 + .8 * rng.u(); a.layMul[rng.i(L)] = 1 + .6 * rng.u(); connectAll(a, 60, 1.1); saved.clear(); slackHit(); relaxAll(5);
}

// cross: take the routes of some nets from another good board, rip what they hit, reconnect
void cross(const vector<Route>& o) {
  vector<uint8_t> in(B.nets.size(), 0); double f = .15 + .5 * rng.u(); for (int n : work) if (rng.u() < f) in[n] = 1;
  for (int n : work) if (in[n]) { unindex(n); R[n] = o[n]; reindex(n); }
  for (int n : work) if (in[n]) { vector<int> hits; for (auto& e : R[n].e) if (e.alive) legalSeg(n, e.layer, R[n].n[e.a].p, R[n].n[e.b].p, &hits); for (auto& v : R[n].n) if (v.alive && v.via) legalVia(n, v.p, v.item, &hits);
      std::sort(hits.begin(), hits.end()); hits.erase(std::unique(hits.begin(), hits.end()), hits.end()); vector<Item> hi; for (int id : hits) hi.push_back(items[id]);
      for (auto& it : hi) { if (in[it.net]) continue; push(it.net); if (it.kind == TRACK) ripChain(it.net, it.ref); else delNode(it.net, it.ref); } }
  if (!dirty.empty()) { Tune a; a.pen = .5 + 3 * rng.u(); connectAll(a, 40, 1.15); } saved.clear(); slackHit(); relaxAll(5);
}

void run(const string& out, double t0, double T) {
  tStart = t0; outPath = out; isDirty.assign(B.nets.size(), 0); double end = t0 + T - std::min(8.0, 1 + T * 0.02), span = end - nowS();
  auto env = [](const char* k, double d) { return getenv(k) ? atof(getenv(k)) : d; };
  initGrid(.1);
  // stage 0: each net on the empty board.  A failure here is an access or rule problem, not congestion.
  alone.assign(B.nets.size(), 0); double sum = 0; for (int n : work) { push(n); Tune a; a.pen = 1e9; bool ok = connectAll(a, 0, 1); relax(n, 30); sum += alone[n] = cost(n); if (!ok) fprintf(stderr, "cannot be connected even alone: %s (%d open)\n", B.nets[n].name.c_str(), R[n].open); rollback(); }
  slackHit(); fprintf(stderr, "sum of nets routed alone: %.1f\n", sum);
  // stage 1: a complete board early, conflicts allowed at a rising price
  routeAll(); logLine("initial", t0); keep(best, planesOk() ? total() : 1e17); write(out, best.r);
  // stage 2: independent starts, each annealed on the coarse grid
  vector<Sol> elite; double tA = env("TA", std::max(8.0, T / 28)), A = env("FA", 0.45), T0 = env("T0", 4); initGrid(.2);
  auto insert = [&](Sol s) { for (auto& e : elite) if (std::fabs(e.c - s.c) < 0.3) { if (s.c < e.c) e = s; return; } elite.push_back(s); std::sort(elite.begin(), elite.end(), [](const Sol& a, const Sol& b) { return a.c < b.c; }); if (elite.size() > 6) elite.pop_back(); };
  double tB = nowS() + span * A; int starts = 0; tA = std::min(tA, span * A);
  while (nowS() < tB - tA * .5) { if (starts++) { clearAll(); routeAll(); } Sol s = anneal(std::min(tB, nowS() + tA), T0, .15); fprintf(stderr, "%7.1fs start %d: %.2f\n", nowS() - t0, starts, s.c); if (anyOpen()) for (int n : work) if (R[n].open) fprintf(stderr, "still open: %s %d\n", B.nets[n].name.c_str(), R[n].open); if (s.r.size()) insert(s); }
  // stage 3: kick one of the best boards out of its local optimum and anneal again
  double tC = t0 + T * 0.93, tK = env("TK", std::max(3.0, T / 115)); int kicks = 0, wins = 0;
  while (nowS() < tC - tK * .5 && !elite.empty()) { int k = std::min((int)(rng.u() * rng.u() * (double)elite.size()), (int)elite.size() - 1); double c0 = elite[k].c; load(elite[k].r); int k2 = rng.i((int)elite.size()); bool x = k2 != k && rng.u() < .7; if (x) cross(elite[k2].r); else kick(); Sol s = anneal(std::min(tC, nowS() + tK), T0 * .4, .1); kicks++;
    if (s.c < c0 - 1e-3 && s.r.size()) { wins++; fprintf(stderr, "%7.1fs %s %d: %.2f -> %.2f\n", nowS() - t0, x ? "cross" : "kick", kicks, c0, s.c); elite[k] = s; std::sort(elite.begin(), elite.end(), [](const Sol& a, const Sol& b) { return a.c < b.c; }); } else if (s.r.size() && s.c < elite.back().c) insert(s); }
  // stage 4: fine grid, cold
  if (best.r.size()) load(best.r); initGrid(.1); anneal(end, .3, .01);
  load(best.r); vector<Route> safe = best.r;
  for (int s = 0; s < 60 && nowS() < t0 + T - 0.7; s++) for (int n : work) { relax(n, 3); compact(n); }
  int bad = verify(); logLine("final", t0); fprintf(stderr, "starts %d, kicks %d, improved %d; self-check: %d clearance faults, planes %s\n", starts, kicks, wins, bad, planesOk() ? "whole" : "BROKEN"); write(out, bad || !planesOk() ? safe : R);
}
