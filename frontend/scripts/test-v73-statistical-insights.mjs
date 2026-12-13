import test from 'node:test'
import assert from 'node:assert/strict'
import {buildInsights} from '../src/lib/statistical-insights.ts'
const sample=(n,wins,g,a,tech=5)=>({form:{matches:n,wins},metrics:{
  'Atılan gol':{average:g,sample_size:n},'Yenilen gol':{average:a,sample_size:n},
  'Korner':{average:6,sample_size:tech},'İlk yarı korner':{average:null,sample_size:0},
  'Sarı kart':{average:2,sample_size:tech},'Kırmızı kart':{average:0,sample_size:tech}
}})
const input=()=>({teams:[{name:'Ev',samples:{'all-5':sample(5,4,2,1),'all-20':sample(20,10,1.5,1.2),'home-10':sample(10,7,2,1)}},
{name:'Dep',samples:{'all-5':sample(5,1,1,2),'all-20':sample(20,8,1.4,1.5),'away-10':sample(10,3,1,2,4)}}],analysis:{elo:[1600,1500]}})
test('descriptive notes and frozen Elo stay separate; input not changed',()=>{
 const x=input(), before=JSON.stringify(x), result=buildInsights(x)
 assert.equal(JSON.stringify(x),before)
 assert.ok(result.some(r=>r.title==='Ev · Güncel form'&&r.text.includes('4 galibiyet')))
 assert.ok(result.some(r=>r.title==='Ev · Form trendi'&&r.text.includes('örtüşür')))
 assert.ok(result.some(r=>r.title.includes('Elo')&&r.text.includes('100 puan önde')))
 assert.ok(result.some(r=>r.title==='Dep · Deplasman'))
})
test('small technical samples cannot enter comparison; actual zero remains zero',()=>{
 const x=input(), rows=buildInsights(x)
 assert.ok(rows.some(r=>r.title==='Korner · Sınırlı veri'&&r.text.includes('diğer takımda yeterli örnek yok')))
 assert.ok(rows.some(r=>r.title==='Kırmızı kart · Sınırlı veri'&&r.text.includes('0 (5 maç)')))
 assert.ok(rows.some(r=>r.title==='İlk yarı korner · Yetersiz veri'))
})
test('no invented stats or Elo for missing data',()=>{
 const x={teams:[{name:'A',samples:{}},{name:'B',samples:{}}],analysis:null}
 const rows=buildInsights(x)
 assert.ok(rows.every(r=>r.tone==='warning'))
 assert.ok(!rows.some(r=>r.title.includes('Elo')))
 assert.deepEqual(buildInsights({teams:[]}),[])
})
test('invalid non-finite averages, insufficient samples and impossible sample sizes rejected',()=>{
 const x=input(); x.teams[0].samples['home-10'].metrics.Korner.average=NaN
 x.teams[1].samples['away-10'].metrics.Korner={average:9,sample_size:11}
 x.analysis.elo=[1500,Infinity]
 const rows=buildInsights(x)
 assert.ok(rows.some(r=>r.title==='Korner · Yetersiz veri'))
 assert.ok(!rows.some(r=>r.title.includes('Elo')))
})
