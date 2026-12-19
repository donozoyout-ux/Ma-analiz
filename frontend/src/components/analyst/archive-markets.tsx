import { useState } from 'react'
import { QuickMarkets, type QuickMarket } from '../quick-markets'
import type { Model } from './archive-lab'
import type { Match, useFeed } from '@/lib/data'
import { Meter } from '@/components/ds/football'

type RecordsList = ReturnType<typeof useFeed>['publications']
type Row = [string,number]
type Card = {key:string;title:string;rows:Row[];samples:number[];history?:string;technical?:boolean}
const pct=(v:number)=>'%'+(100*v).toLocaleString('tr-TR',{maximumFractionDigits:2})

function accuracy(records:RecordsList,match:Match,key?:string) {
  if(!key)return 'Bu eşikte tahmin kaydı yok'
  const results=new Map<string,string>()
  const cutoff=Math.min(Date.now(),match.kickoff)
  for(const p of records){
    const time=Date.parse(p.kickoff)
    if(!p.match_id||p.match_id===match.id||p.league!==match.leagueKey||
      !(Date.parse(p.created_at)<time&&time<cutoff))continue
    const e=p.evaluation?.[key]
    if(!e?.verified||!['correct','incorrect'].includes(e.status)||!Number.isInteger(e.actual)||
      !Array.isArray(p.output?.[key])||p.output?.[key]?.length!==(key==='1X2'?3:2)||
      e.actual===null||e.actual<0||e.actual>=(key==='1X2'?3:2))continue
    results.set(p.match_id,results.has(p.match_id)?'duplicate':e.status)
  }
  const valid=[...results.values()].filter(x=>x!=='duplicate')
  const hits=valid.filter(x=>x==='correct').length
  if(!valid.length)return 'Doğrulanmış sonuç yok'
  return hits+'/'+valid.length+' doğru · '+(valid.length<5?'Yetersiz veri':pct(hits/valid.length))
}

function cards(d:Model){
  const s=d.simulation
  const ready=s&&s.trials>0&&d.sample.length===2&&d.sample.every(n=>n>=5)
  function binary(n?:number,yes='Üst',no='Alt'):Row[]{
    if(!ready||n==null||!Number.isInteger(n)||n<0||n>s.trials)return []
    return [[yes,n/s.trials],[no,1-n/s.trials]]
  }
  const list:Card[]=[
    {key:'1x2',title:'Maç sonucu',history:'1X2',samples:d.sample,
      rows:ready?s.outcomes.map((v,i):Row=>[['1 · Ev','X · Beraberlik','2 · Dep.'][i],v/s.trials]):[]},
    {key:'o25',title:'2,5 gol',history:'OVER_2_5',samples:d.sample,rows:binary(s?.over25)},
    {key:'btts',title:'Karşılıklı gol',history:'BTTS',samples:d.sample,rows:binary(s?.btts,'Var','Yok')},
    {key:'o15',title:'1,5 gol',samples:d.sample,rows:binary(s?.over15)},
    {key:'o35',title:'3,5 gol',samples:d.sample,rows:binary(s?.over35)},
  ]
  function lines(metric:string,title:string,thresholds:number[],history:Record<number,string>={}){
    const ms=d.metrics.map(group=>group[metric])
    const samples=ms.map(m=>m?.n??0)
    for(const line of thresholds){
      const values=ms.map(m=>m?.['over'+line])
      const rows:Row[]=samples.length===2&&samples.every(n=>n>=5)&&values.every(v=>Number.isFinite(v)&&v>=0&&v<=1)
        ?values.map((v,i):Row=>[i?'Dep. takımı · Üst':'Ev takımı · Üst',v]):[]
      list.push({key:metric+line,title:title+' · '+line+',5',history:history[line],technical:true,samples,rows})
    }
  }
  lines('half_goals','İlk yarı gol',[0,1])
  lines('corners','Korner',[8,9,10],{9:'CORNERS_OVER_9.5'})
  lines('yellow','Sarı kart',[3,4],{3:'YELLOW_CARDS_OVER_3.5'})
  lines('red','Kırmızı kart',[0],{0:'RED_CARDS_OVER_0.5'})
  lines('half_corners','İlk yarı korner',[3,4])
  lines('cards','Sarı + kırmızı kart',[3,4,5])
  return list
}

export function ArchiveMarkets({model,failed,match,publications}:{
  model?:Model;failed:boolean;match:Match;publications:RecordsList
}){
  const [choice,change]=useState<QuickMarket|null>(null)
  const selector=<QuickMarkets value={choice} change={change}/>
  if(!model)return <>{selector}<p role="status" className="text-xs">{failed?'Arşiv alınamadı. Üst panelden tekrar deneyin.':'Marketler hesaplanıyor…'}</p></>
  const visible=cards(model).filter(c=>!choice||c.key===choice.card)
  return <>
    {selector}
    <p className="text-xs leading-relaxed text-muted-foreground">Ev ve dep. satırları iki takımın seçilen maçlarındaki toplamları gösterir. İsabet, aynı ligdeki önceki doğrulanmış tahminlerin son kayıtlarından hesaplanır. Güncel simülasyonun başarı ölçümü değildir.</p>
    <div className="grid gap-3 md:grid-cols-2">
      {visible.map(c=><article data-archive-market={c.key} key={c.key} className="flex min-w-0 flex-col gap-2 rounded-xl border bg-card/80 p-4 text-xs">
        <div className="flex flex-wrap items-center justify-between gap-1">
          <h3 className="text-sm font-semibold">{c.title}</h3>
          <span className="rounded-md bg-primary/10 px-2 py-1 text-primary">{c.technical?'Geçmiş sıklık':'Simülasyon'}</span>
        </div>
        {c.rows.length?c.rows.filter((_,i)=>!choice||c.technical||i===(c.key==='1x2'?choice.index:0)).map(([label,v])=><div key={label} className="space-y-1">
          <div className="flex flex-wrap justify-between gap-1"><span>{label}</span>
            <b className="font-mono">{pct(v)}{c.technical&&!choice?' · Alt '+pct(1-v):''}</b>
          </div>
          <Meter value={100*v} tone="primary" label={c.title+' '+label}/>
        </div>):<p>{c.technical&&failed?'İstatistikler yenilenemedi. Arşiv analizinden tekrar deneyin.':c.technical&&model.technical==='LOADING'?'İstatistikler yükleniyor…':'Yetersiz veri · Her takım için en az 5 doğrulanmış maç gerekir.'}</p>}
        <div className="mt-auto space-y-1 border-t pt-2 text-muted-foreground">
          <div>Ev / Dep. · {c.samples.join(' / ')} maç</div>
          <div>İsabet · {accuracy(publications,match,c.history)}</div>
        </div>
      </article>)}
    </div>
  </>
}
