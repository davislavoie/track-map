// Best downhill line from every cell of one tile. Built and called by pipeline/spots.py.
//   gain of a step = drop * quality - COST * distance * (1 - quality)      best[c] = max(0, max over lower cells (gain + best[n]))
// Cells are visited from low to high, so best[n] is final before anything above it asks.
#include <math.h>
#include <stdint.h>
#include <stdlib.h>

static const float COST = 0.12f, MIN_GRADE = 0.05f, FULL_GRADE = 0.18f;
static const float *Z;
static int cmp(const void *a, const void *b) {
  float x = Z[*(const int32_t *)a], y = Z[*(const int32_t *)b];
  return (x > y) - (x < y);
}

// z: metres (NaN = no data); q: 0-1 quality, < 0 = never enter; px: ground metres per cell; next: index or -1
int trace(const float *z, const float *q, int h, int w, float px, float *best, int32_t *next) {
  static const int DR[16] = {-1,-1,-1,0,0,1,1,1,-2,-2,-1,-1,1,1,2,2}, DC[16] = {-1,0,1,-1,1,-1,0,1,-1,1,-2,2,-2,2,-1,1};
  int n = 0;
  int32_t *order = malloc(sizeof(int32_t) * (size_t)h * w);
  if (!order) return 1;
  for (int i = 0; i < h * w; i++) { best[i] = 0; next[i] = -1; if (z[i] == z[i] && q[i] >= 0) order[n++] = i; }
  Z = z;
  qsort(order, n, sizeof(int32_t), cmp);
  for (int k = 0; k < n; k++) {
    int i = order[k], r = i / w, c = i % w;
    for (int d = 0; d < 16; d++) {
      int a = r + DR[d], b = c + DC[d];
      if (a < 0 || b < 0 || a >= h || b >= w) continue;
      int j = a * w + b;
      if (!(z[j] < z[i]) || q[j] < 0) continue;
      if (d >= 8) {   // a knight's move must not jump over a blocked cell
        int m1 = (r + DR[d] / 2) * w + c + DC[d] / 2, m2 = (r + (DR[d] - DR[d] / 2)) * w + c + (DC[d] - DC[d] / 2);
        if (q[m1] < 0 || q[m2] < 0) continue;
      }
      float dist = px * (d >= 8 ? 2.236f : (DR[d] && DC[d]) ? 1.4142f : 1.f), drop = z[i] - z[j], grade = drop / dist;
      float g = (grade - MIN_GRADE) / (FULL_GRADE - MIN_GRADE);   // flat traverses earn nothing
      float s = .5f * (q[i] + q[j]) * (g < 0 ? 0 : g > 1 ? 1 : g);
      float v = drop * s - COST * dist * (1 - s) + best[j];
      if (v > best[i]) { best[i] = v; next[i] = j; }
    }
  }
  free(order);
  return 0;
}
