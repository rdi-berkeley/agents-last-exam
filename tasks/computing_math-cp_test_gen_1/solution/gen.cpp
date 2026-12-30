// Audit oracle generator for Binary String Copying (Codeforces 1849C).
// Built from the problem structure: canonical pair (first 1 >= l, last 0 <= r) decides the copy.
// Seeds 1-20: many small cases (n, m <= 100). Seeds 21-50: one maximum-size case each,
// one family per seed group. Every case satisfies 1 <= l <= r <= n and sum n, sum m <= 200000.
#include <bits/stdc++.h>
using namespace std;
typedef long long ll;

static mt19937_64 R;
static ll rnd(ll a, ll b) { return uniform_int_distribution<ll>(a, b)(R); }

struct Case { string s; vector<pair<int,int>> q; };
static string out;
static void emit(const vector<Case>& cs) {
    out += to_string(cs.size()) + "\n";
    for (auto& c : cs) {
        out += to_string(c.s.size()) + " " + to_string(c.q.size()) + "\n" + c.s + "\n";
        for (auto& p : c.q) { out += to_string(p.first); out += ' '; out += to_string(p.second); out += '\n'; }
    }
    fwrite(out.data(), 1, out.size(), stdout);
}

static string randstr(int n, int pct1) { string s(n, '0'); for (auto& ch : s) if (rnd(0, 99) < pct1) ch = '1'; return s; }

// ---- small cases: boundaries, no-ops, collapsing windows, duplicates ----
static Case small_case(int kind) {
    int n = (int)rnd(1, 100), m = (int)rnd(1, 100);
    string s;
    switch (kind % 7) {
        case 0: s = randstr(n, 50); break;
        case 1: s = string(n, kind % 2 ? '0' : '1'); break;                // all-0 / all-1
        case 2: { int a = (int)rnd(0, n); s = string(a, '0') + string(n - a, '1'); break; } // sorted
        case 3: { int a = (int)rnd(0, n); s = string(a, '1') + string(n - a, '0'); break; } // reverse sorted
        case 4: for (int i = 0; i < n; i++) s += (i % 2 ? '0' : '1'); break;  // alternating
        case 5: { int a = (int)rnd(0, n); s = string(a, '0') + string(n - a, '1');      // sorted except a window
                  if (n >= 2) { int p = (int)rnd(0, n - 2); swap(s[p], s[p + 1]); } break; }
        default: s = randstr(n, (int)rnd(5, 95)); break;
    }
    Case c; c.s = s;
    for (int i = 0; i < m; i++) {
        int t = (int)rnd(0, 4), l, r;
        if (t == 0) { l = r = (int)rnd(1, n); }
        else if (t == 1) { l = (int)rnd(1, n); r = min(n, l + (int)rnd(0, 3)); }
        else if (t == 2) { l = 1; r = n; }
        else { l = (int)rnd(1, n); r = (int)rnd(l, n); }
        c.q.push_back({l, r});
        if (rnd(0, 3) == 0) c.q.push_back(c.q.back());                     // duplicates
    }
    if ((int)c.q.size() > 100) c.q.resize(100);
    return c;
}

int main(int argc, char** argv) {
    int seed = argc > 1 ? atoi(argv[1]) : 1;
    R.seed(1000003ULL * seed + 7);
    const int N = 200000;
    vector<Case> cs;
    if (seed == 1) {                                                         // the statement's sample
        cs.push_back({"101100", {{1,2},{1,3},{2,4},{5,5},{1,6}}});
        cs.push_back({"100111", {{2,2},{1,4},{1,3},{1,2}}});
        cs.push_back({"0", {{1,1}}});
    }
    if (seed <= 20) {
        int k = (int)rnd(30, 120);
        for (int i = 0; i < k; i++) cs.push_back(small_case(i + seed));
        emit(cs); return 0;
    }
    Case c;
    int fam = seed <= 23 ? 0 : seed <= 26 ? 1 : seed <= 29 ? 2 : seed <= 32 ? 3 : seed <= 35 ? 4 : seed <= 38 ? 5 : 6;
    if (fam == 0) {
        // One 1 then zeros: every (1, r) moves the 1 to r -> N distinct copies whose
        // sum-of-random-weights hashes form a birthday set.
        c.s = "1" + string(N - 1, '0');
        for (int r = 1; r <= N; r++) c.q.push_back({1, r});
        shuffle(c.q.begin(), c.q.end(), R);
    } else if (fam == 1) {
        // Long runs around one inversion: 0^K 10 1^K. Every query is the same copy, but a
        // solution that walks the runs to normalise (l, r) does Theta(K) work per query.
        int K = (N - 2) / 2;
        c.s = string(K, '0') + "10" + string(K, '1');
        for (int i = 0; i < N; i++) c.q.push_back({K + 1 - (int)rnd(0, 50), K + 2 + (int)rnd(0, 50)});
    } else if (fam == 2) {
        // Distinct canonical pairs (x, y) and (x+3, y-104729): equal under l*104729 + 3*r style packings,
        // plus random wide queries.
        c.s = randstr(N, 50);
        const int D = 104729;
        while ((int)c.q.size() < 60000) {
            int x = (int)rnd(0, N - D - 10), y = (int)rnd(x + 4, N - D - 1);
            if (c.s[x] == '1' && c.s[x + 3] == '1' && c.s[y] == '0' && c.s[y + D] == '0') {
                c.q.push_back({x + 1, y + D + 1});
                c.q.push_back({x + 4, y + 1});
            }
        }
        while ((int)c.q.size() < N) { int l = (int)rnd(1, N), r = (int)rnd(l, N); c.q.push_back({l, r}); }
        shuffle(c.q.begin(), c.q.end(), R);
    } else if (fam == 3) {
        // Anti unordered_set: many distinct canonical pairs whose packed key x + y*n is a multiple of
        // the libstdc++ bucket count reached at ~85k elements (85229), then repeated lookups.
        const int P = 85229;
        c.s = string(P, '1') + string(N - P, '0');
        vector<pair<int,int>> d;
        for (ll y = P; y < N && (int)d.size() < 85000; y++) {
            ll x = ((-(y % P) * (N % P)) % P + P) % P;                      // x + y*N = 0 (mod P)
            d.push_back({(int)x + 1, (int)y + 1});
        }
        c.q = d;
        while ((int)c.q.size() < N) c.q.push_back(d[rnd(0, d.size() - 1)]);
    } else if (fam == 4) {
        // Alternating string; windows of length 2^10 starting at multiples of 1024: equal number of
        // ones and equal "moment" of positions, so a mod-2^64 polynomial hash with base = 1 mod 2^23
        // cannot separate them. Plus random windows of other lengths.
        for (int i = 0; i < N; i++) c.s += (i % 2 ? '0' : '1');
        for (int len : {1024, 2048, 4096, 1022, 2046})
            for (int o = 1; o + len - 1 <= N; o += 1024) c.q.push_back({o, o + len - 1});
        while ((int)c.q.size() < N) {
            int l = (int)rnd(1, N), r = (int)rnd(l, N);
            c.q.push_back({l, r});
        }
        shuffle(c.q.begin(), c.q.end(), R);
    } else if (fam == 5) {
        // Random string, random wide queries: ~2e5 distinct copies (birthday pressure on any
        // 32-bit or packed key), half of them repeated.
        c.s = randstr(N, (int)rnd(30, 70));
        for (int i = 0; i < N / 2; i++) { int l = (int)rnd(1, N), r = (int)rnd(l, N); c.q.push_back({l, r}); c.q.push_back({l, r}); }
        shuffle(c.q.begin(), c.q.end(), R);
    } else {
        // Many distinct copies, each repeated twice: a hash that sorts on a partial key and
        // compares neighbours overcounts when two copies tie on the partial key.
        c.s = randstr(N, 50);
        for (int i = 0; i < N / 2; i++) { int l = (int)rnd(1, N / 2), r = (int)rnd(N / 2 + 1, N); c.q.push_back({l, r}); c.q.push_back({l, r}); }
        shuffle(c.q.begin(), c.q.end(), R);
    }
    cs.push_back(c);
    emit(cs);
    return 0;
}
