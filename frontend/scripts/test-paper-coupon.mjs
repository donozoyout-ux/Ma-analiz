import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { test } from 'node:test'
import ts from 'typescript'
async function moduleUrl(path, replacements={}) {
  let source=await readFile(new URL(path,import.meta.url),'utf8')
  for(const [from,to] of Object.entries(replacements)) source=source.replace(from,to)
  const js=ts.transpileModule(source,{compilerOptions:{module:ts.ModuleKind.ESNext,target:ts.ScriptTarget.ES2022}}).outputText
  return 'data:text/javascript;base64,'+Buffer.from(js).toString('base64')
}
const odds=await moduleUrl('../src/lib/odds-list.ts')
const {candidates,sampleCoupon,summarize,legResult,readSaved}=await import(await moduleUrl('../src/lib/paper-coupon.ts',{"'./odds-list'":JSON.stringify(odds)}))
const now=Date.parse('2026-12-15T12:00:00Z')
const kickoff='2026-12-15T13:00:00Z'
function fixture(id){return {id,date:'2026-12-15',league_id:'de.bl1',home_team:'Home '+id,away_team:'Away '+id,status:'NOT_STARTED',kickoff_time:kickoff,score:null}}
function forecast(id){return {match_id:id,league:'de.bl1',home_team:'Home '+id,away_team:'Away '+id,kickoff,created_at:'2026-12-15T11:00:00Z',output:{'1X2':[.6,.25,.15],BTTS:[.4,.6]},data_sha256:'a'.repeat(64),model:'test',experimental:true,publishable:false}}
test('paper simulation only reads eligible frozen records and never invents odds',()=>{
  const legs=candidates([fixture('a'),fixture('b')],[forecast('a'),forecast('b')],now)
  assert.equal(legs.length,10)
  const sample=sampleCoupon(legs,now)
  assert.equal(sample.length,2)
  assert.equal(sample[0].selection,'1')
  assert.equal(summarize(sample,now).totalQuote,null)
  assert.equal(summarize([sample[0],sample[0]],now),null)
  assert.equal(sampleCoupon(legs,Date.parse(kickoff)).length,0)
})
test('ambiguous, blocked, live and expired fixtures are excluded',()=>{
  assert.equal(candidates([fixture('a'),fixture('a')],[forecast('a')],now).length,0)
  assert.equal(candidates([{...fixture('a'),status:'LIVE'}],[forecast('a')],now).length,0)
  assert.equal(candidates([{...fixture('a'),score:[0,0]}],[forecast('a')],now).length,0)
  assert.equal(candidates([{...fixture('a'),league_id:'tr.1'}],[forecast('a')],now).length,0)
  assert.equal(candidates([fixture('a')],[forecast('a')],Date.parse(kickoff)).length,0)
})
test('saved simulation checks actual verified selection rather than top model pick',()=>{
  const legs=sampleCoupon(candidates([fixture('a'),fixture('b')],[forecast('a'),forecast('b')],now),now)
  const c={id:'local',createdAt:now,legs}
  assert.equal(readSaved(JSON.stringify([c])).length,1)
  assert.equal(readSaved(JSON.stringify([{...c,legs:[legs[0],legs[0]]}])).length,0)
  const p={...forecast('a'),evaluation:{'1X2':{status:'incorrect',actual:1,verified:false}}}
  const later=Date.parse(kickoff)+3600000
  assert.equal(legResult(legs[0],[p],later),'Doğrulama bekliyor')
  p.evaluation['1X2'].verified=true
  assert.equal(legResult(legs[0],[p],later),'Tutmadı')
  assert.equal(legResult(legs[0],[{...p,data_sha256:'b'.repeat(64)}],later),'Doğrulama bekliyor')
})
