/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "mapobs_page_plan.h"
#include <assert.h>
#include <stdio.h>

static void exhaustive(void)
{
    unsigned long long checked=0;
    for(uint32_t columns=74;columns<=90;columns+=4)
      for(uint32_t rows=6;rows<=100;++rows)
       for(uint32_t count=1;count<=MAPOBS_MAX_DESCRIPTORS;++count){
         MapobsPagePlan p;
         uint32_t cursor=0;
         assert(MapobsPlan(columns,rows,count,&p));
         assert(p.per>0 && p.per+MAPOBS_RESERVED_ROWS<=rows);
         for(uint32_t page=0;page<p.pages;++page){
             uint32_t first,end;
             assert(MapobsBounds(&p,page,&first,&end));
             assert(first==cursor && end>first && end-first<=p.per);
             cursor=end;
         }
         assert(cursor==count);
         uint32_t a,b;
         assert(!MapobsBounds(&p,p.pages,&a,&b));
         ++checked;
       }
    printf("PASS %llu bounded geometry cases (no gaps, duplicates, wrap or final-row scroll)\n",checked);
}

static void navigation(void)
{
    MapobsPagePlan p;MapobsView v={0,0,0,0};
    assert(MapobsPlan(80,25,78,&p)&&p.per==20&&p.pages==4);
    assert(MapobsKey(&p,&v,'n')==MAPOBS_IGNORE); /* no output yet */
    assert(MapobsRendered(&p,&v));
    assert(MapobsKey(&p,&v,'f')==MAPOBS_IGNORE);
    assert(MapobsKey(&p,&v,'p')==MAPOBS_IGNORE);
    assert(MapobsKey(&p,&v,0)==MAPOBS_IGNORE);
    assert(MapobsKey(&p,&v,'n')==MAPOBS_REDRAW&&v.current==1);
    assert(MapobsKey(&p,&v,'n')==MAPOBS_IGNORE); /* pending render */
    assert(MapobsRendered(&p,&v));
    assert(MapobsKey(&p,&v,'P')==MAPOBS_REDRAW&&v.current==0);
    assert(MapobsRendered(&p,&v));
    assert(MapobsKey(&p,&v,'N')==MAPOBS_REDRAW&&v.current==1);
    assert(MapobsRendered(&p,&v));
    assert(MapobsKey(&p,&v,'n')==MAPOBS_REDRAW&&v.current==2);
    assert(MapobsRendered(&p,&v));
    assert(MapobsKey(&p,&v,'n')==MAPOBS_REDRAW&&v.current==3);
    assert(MapobsKey(&p,&v,'f')==MAPOBS_IGNORE);
    assert(MapobsRendered(&p,&v));
    assert(MapobsKey(&p,&v,'n')==MAPOBS_IGNORE);
    assert(MapobsKey(&p,&v,'f')==MAPOBS_FINISH&&v.finished&&!v.cancelled);
    assert(MapobsKey(&p,&v,'p')==MAPOBS_IGNORE);
    MapobsView quit={0,0,0,0};
    assert(MapobsRendered(&p,&quit));
    assert(MapobsKey(&p,&quit,'Q')==MAPOBS_CANCEL&&quit.cancelled&&!quit.finished);
    assert(MapobsKey(&p,&quit,'f')==MAPOBS_IGNORE);
    MapobsView single={0,0,0,0};
    assert(MapobsPlan(80,25,1,&p)&&p.pages==1);
    assert(MapobsKey(&p,&single,'f')==MAPOBS_IGNORE);
    assert(MapobsRendered(&p,&single));
    assert(MapobsKey(&p,&single,'f')==MAPOBS_FINISH);
    assert(MapobsPlan(80,50,78,&p)&&p.per==45&&p.pages==2);
    assert(!MapobsPlan(73,25,78,&p));
    assert(!MapobsPlan(80,5,78,&p));
    assert(!MapobsPlan(80,25,0,&p));
    assert(!MapobsPlan(80,25,2049,&p));
    puts("PASS manual navigation: next/previous, render-before-advance, early finish rejected, final acknowledgment, cancel, 25/50 rows");
}

int main(void){exhaustive();navigation();return 0;}
