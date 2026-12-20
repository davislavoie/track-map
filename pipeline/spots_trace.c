// Best downhill line from every cell of one tile, and the area draining through each cell. Built and called by pipeline/spots.py.
//   gain of a step = drop * s - COST * distance * (1 - s),  s = quality * grade term * fall term
//   best[c] = max(0, max over lower cells (gain + best[n]))
//   fall term = how close the step is to the fall line: step grade / steepest grade there (the cosine of the angle off it), so a long
//   traverse across a steep face earns little even though it loses height.
// Cells are visited from low to high, so best[n] is final before anything above it asks.
#include <math.h>
#include <stdint.h>
#include <stdlib.h>

static const float MIN_GRADE = 0.05f, FULL_GRADE = 0.18f;
static const int DR[16] = {-1,-1,-1,0,0,1,1,1,-2,-2,-1,-1,1,1,2,2}, DC[16] = {-1,0,1,-1,1,-1,0,1,-1,1,-2,2,-2,2,-1,1};
static const float *Z;
static int cmp(const void *a, const void *b) {
  float x = Z[*(const int32_t *)a], y = Z[*(const int32_t *)b];
  return (x > y) - (x < y);
}

// D8 flow accumulation: acc[i] = number of cells draining through i (itself included). NaN cells drain nowhere.
int flowacc(const float *z, int h, int w, float *acc) {
  int n = 0;
  int32_t *order = malloc(sizeof(int32_t) * (size_t)h * w);
  if (!order) return 1;
  for (int i = 0; i < h * w; i++) { acc[i] = 1; if (z[i] == z[i]) order[n++] = i; }
  Z = z;
  qsort(order, n, sizeof(int32_t), cmp);
  for (int k = n - 1; k >= 0; k--) {   // high to low
    int i = order[k], r = i / w, c = i % w, to = -1;
    float best = 0;
    for (int d = 0; d < 8; d++) {
      int a = r + DR[d], b = c + DC[d];
      if (a < 0 || b < 0 || a >= h || b >= w) continue;
      int j = a * w + b;
      if (!(z[j] == z[j])) continue;
      float g = (z[i] - z[j]) / ((DR[d] && DC[d]) ? 1.4142f : 1.f);
      if (g > best) { best = g; to = j; }
    }
    if (to >= 0) acc[to] += acc[i];
  }
  free(order);
  return 0;
}

// z: metres (NaN = no data); q: 0-1 quality, < 0 = never enter; px: ground metres per cell; next: index or -1
// cost: what a metre on poor ground costs; fall_lo/fall_hi: cosine off the fall line that earns nothing / everything
int trace(const float *z, const float *q, int h, int w, float px, float *best, int32_t *next, float cost, float fall_lo, float fall_hi) {
  int n = 0;
  int32_t *order = malloc(sizeof(int32_t) * (size_t)h * w);
  if (!order) return 1;
  for (int i = 0; i < h * w; i++) { best[i] = 0; next[i] = -1; if (z[i] == z[i] && q[i] >= 0) order[n++] = i; }
  Z = z;
  qsort(order, n, sizeof(int32_t), cmp);
  for (int k = 0; k < n; k++) {
    int i = order[k], r = i / w, c = i % w;
    float steep = 0;   // the fall line's grade here
    for (int d = 0; d < 8; d++) {
      int a = r + DR[d], b = c + DC[d];
      if (a < 0 || b < 0 || a >= h || b >= w || !(z[a * w + b] == z[a * w + b])) continue;
      float g = (z[i] - z[a * w + b]) / (px * ((DR[d] && DC[d]) ? 1.4142f : 1.f));
      if (g > steep) steep = g;
    }
    for (int d = 0; d < 16; d++) {
      int a = r + DR[d], b = c + DC[d];
      if (a < 0 || b < 0 || a >= h || b >= w) continue;
      int j = a * w + b;
      if (!(z[j] < z[i]) || q[j] < 0) continue;
      if (d >= 8) {   // a knight's move must not jump over a blocked cell
        int m1 = (r + DR[d] / 2) * w + c + DC[d] / 2, m2 = (r + (DR[d] - DR[d] / 2)) * w + c + (DC[d] - DC[d] / 2);
        if (q[m1] < 0 || q[m2] < 0) continue;
      } else if (DR[d] && DC[d] && q[r * w + b] < 0 && q[a * w + c] < 0) continue;   // nor a diagonal slip between two (a stream drawn corner to corner)
      float dist = px * (d >= 8 ? 2.236f : (DR[d] && DC[d]) ? 1.4142f : 1.f), drop = z[i] - z[j], grade = drop / dist;
      float g = (grade - MIN_GRADE) / (FULL_GRADE - MIN_GRADE);   // flat traverses earn nothing
      float f = steep > 0 ? ((grade / steep) - fall_lo) / (fall_hi - fall_lo) : 1;   // sideways across the slope earns nothing either
      float s = .5f * (q[i] + q[j]) * (g < 0 ? 0 : g > 1 ? 1 : g) * (f < 0 ? 0 : f > 1 ? 1 : f);
      float v = drop * s - cost * dist * (1 - s) + best[j];
      if (v > best[i]) { best[i] = v; next[i] = j; }
    }
  }
  free(order);
  return 0;
}
