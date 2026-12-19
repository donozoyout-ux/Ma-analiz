import type { Market } from '@/lib/paper-coupon'

export type QuickMarket = {
  label:string
  market:Market
  index:number
  card:string
  line?:string
}

const choices:QuickMarket[] = [
  {label:'İlk yarı gol',market:'HALF_GOALS_05',index:1,card:'half_goals0'},
  {label:'1,5 Üst',market:'OVER_1_5',index:1,card:'o15'},
  {label:'2,5 Üst',market:'OVER_2_5',index:1,card:'o25'},
  {label:'KG Var',market:'BTTS',index:1,card:'btts'},
  {label:'İlk yarı korner',market:'HALF_CORNERS_35',index:1,card:'half_corners3',line:'3,5 Üst'},
  {label:'İlk yarı korner',market:'HALF_CORNERS_45',index:1,card:'half_corners4',line:'4,5 Üst'},
  {label:'MS korner',market:'CORNERS_OVER_8.5',index:1,card:'corners8',line:'8,5 Üst'},
  {label:'MS korner',market:'CORNERS_OVER_9.5',index:1,card:'corners9',line:'9,5 Üst'},
  {label:'MS korner',market:'CORNERS_OVER_10.5',index:1,card:'corners10',line:'10,5 Üst'},
  {label:'MS 1',market:'1X2',index:0,card:'1x2'},
  {label:'MS 0',market:'1X2',index:1,card:'1x2'},
  {label:'MS 2',market:'1X2',index:2,card:'1x2'},
]
const labels=[...new Set(choices.map(c=>c.label))]

export function QuickMarkets({value,change}:{value:QuickMarket|null;change:(v:QuickMarket|null)=>void}){
  function chip(label:string,active:boolean,next:QuickMarket|null){
    return <button key={label} type="button" aria-pressed={active} onClick={()=>change(next)}
      className={'rounded-md border px-2.5 py-2 text-xs font-medium '+(active?'border-primary/50 bg-primary/10 text-primary':'bg-surface hover:border-primary/50')}>{label}</button>
  }
  return <div className="space-y-2">
    <div role="group" aria-label="Hızlı pazar seçimi" className="flex flex-wrap gap-1.5">
      {chip('Tümü',!value,null)}
      {labels.map(label=>chip(label,value?.label===label,choices.find(c=>c.label===label)!))}
    </div>
    {value?.line&&<div role="group" aria-label="Korner sınırı" className="flex flex-wrap gap-1.5">
      {choices.filter(c=>c.label===value.label).map(c=>chip(c.line!,value.market===c.market,c))}
    </div>}
    {value&&<p className="text-xs text-muted-foreground">{value.label}{value.line?' · '+value.line:
      value.market==='1X2'?' · '+['Ev sahibi','Beraberlik','Deplasman'][value.index]:
      value.market==='HALF_GOALS_05'?' · 0,5 Üst':''}</p>}
  </div>
}
