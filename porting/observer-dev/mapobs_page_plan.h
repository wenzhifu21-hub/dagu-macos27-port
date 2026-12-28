/* SPDX-License-Identifier: BSD-2-Clause-Patent
 * Pure pagination arithmetic and navigation; independent of UEFI/hardware. */
#ifndef MAPOBS_PAGE_PLAN_H
#define MAPOBS_PAGE_PLAN_H
#include <stdint.h>
#include <stddef.h>

#define MAPOBS_MAX_DESCRIPTORS 2048u
#define MAPOBS_RECORD_COLUMNS 73u
#define MAPOBS_RESERVED_ROWS 5u
/* Two header records, one per-page footer, final trailer, one spare row.
 * Requiring one extra column prevents implicit wrap at the last column. */

typedef struct {
    uint32_t columns;
    uint32_t rows;
    uint32_t count;
    uint32_t per;
    uint32_t pages;
} MapobsPagePlan;
typedef struct {
    uint32_t current;
    uint32_t highest_rendered_plus_one;
    int finished;
    int cancelled;
} MapobsView;

enum {
    MAPOBS_IGNORE=0, MAPOBS_REDRAW=1, MAPOBS_FINISH=2, MAPOBS_CANCEL=3
};

static inline int MapobsPlan(uint32_t columns, uint32_t rows, uint32_t count,
                             MapobsPagePlan *p)
{
    if (!p || columns <= MAPOBS_RECORD_COLUMNS ||
        rows <= MAPOBS_RESERVED_ROWS || count == 0 ||
        count > MAPOBS_MAX_DESCRIPTORS) return 0;
    uint32_t per = rows - MAPOBS_RESERVED_ROWS;
    if (per > count) per = count;
    p->columns=columns; p->rows=rows; p->count=count;
    p->per=per; p->pages=1u+(count-1u)/per;
    return 1;
}

static inline int MapobsBounds(const MapobsPagePlan *p,uint32_t page,
                                uint32_t *first,uint32_t *end)
{
    if (!p || !first || !end || !p->per || !p->count ||
        page>=p->pages || page>=(1u+(p->count-1u)/p->per)) return 0;
    *first=page*p->per;
    uint32_t left=p->count-*first;
    *end=*first+(left<p->per?left:p->per);
    return *first<*end && *end<=p->count;
}

static inline int MapobsRendered(const MapobsPagePlan *p,MapobsView *v)
{
    if (!p||!v||v->cancelled||v->finished||v->current>=p->pages||
        v->current>v->highest_rendered_plus_one) return 0;
    if (v->current==v->highest_rendered_plus_one)
        ++v->highest_rendered_plus_one;
    return 1;
}

static inline int MapobsKey(const MapobsPagePlan *p,MapobsView *v,uint16_t key)
{
    if (!p||!v||v->cancelled||v->finished||v->current>=p->pages||
        v->current>=v->highest_rendered_plus_one) return MAPOBS_IGNORE;
    if (key=='q'||key=='Q') {v->cancelled=1;return MAPOBS_CANCEL;}
    if ((key=='n'||key=='N') && v->current+1u<p->pages) {
        ++v->current;return MAPOBS_REDRAW;
    }
    if ((key=='p'||key=='P') && v->current) {
        --v->current;return MAPOBS_REDRAW;
    }
    if ((key=='f'||key=='F') && v->current+1u==p->pages &&
         v->highest_rendered_plus_one==p->pages) {
        v->finished=1;return MAPOBS_FINISH;
    }
    return MAPOBS_IGNORE;
}
#endif
