/* Lab for "The Memory Hierarchy Explained": the same sum, walked two ways.
   cc -O1 rows_cols.c -o rows_cols && ./rows_cols
   Both loops add up the same 10,000 x 10,000 grid. Walking along the rows uses all of each 64-byte cache line that
   memory hands over. Walking down the columns uses one number from each line and moves on. */
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
#define N 10000
static double now(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec + t.tv_nsec / 1e9; }
int main(void) {
    int *a = malloc(sizeof(int) * N * N); if (!a) return 1;
    for (long i = 0; i < (long)N * N; i++) a[i] = i % 7;
    for (int run = 0; run < 3; run++) {
        long s1 = 0, s2 = 0; double t0 = now();
        for (int r = 0; r < N; r++) for (int c = 0; c < N; c++) s1 += a[(long)r * N + c];
        double t1 = now();
        for (int c = 0; c < N; c++) for (int r = 0; r < N; r++) s2 += a[(long)r * N + c];
        double t2 = now();
        if (s1 != s2) return 2;
        printf("rows %.3f s   columns %.3f s   %.1f times slower\n", t1 - t0, t2 - t1, (t2 - t1) / (t1 - t0));
    }
    free(a); return 0;
}
