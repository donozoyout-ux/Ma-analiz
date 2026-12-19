import assert from 'node:assert/strict'
import { test } from 'node:test'
import { readFile } from 'node:fs/promises'
import ts from 'typescript'
async function load(name) {
  const source = await readFile(new URL('../src/lib/' + name + '.ts', import.meta.url), 'utf8')
  const js = ts.transpileModule(source, {compilerOptions: {module: ts.ModuleKind.ESNext}}).outputText
  return import('data:text/javascript;base64,' + Buffer.from(js).toString('base64'))
}
const { singlePick, calendarMarkets } = await load('single-pick')
const { buildInsights } = await load('statistical-insights')
const fixture = {status:'yaklasan', kickoff:2, probs:{h:62,d:21,a:17}, over25:55, btts:45}
test('one strongest selection with stable ties, including complements', () => {
  assert.deepEqual(singlePick(fixture,1),{label:'Ev sahibi kazanır',percent:62})
  assert.deepEqual(singlePick({...fixture,over25:20,btts:80},1),{label:'2,5 gol alt',percent:80})
  assert.deepEqual(singlePick({...fixture,btts:9},1),{label:'Karşılıklı gol yok',percent:91})
})
test('no new pick after kickoff, with a score, or without valid markets', () => {
  assert.equal(singlePick(fixture,2), null)
  for (const data of [{status:'canli'}, {status:'ertelendi'}, {score:[0,0]}, {probs:null,over25:-1,btts:NaN}])
    assert.equal(singlePick({...fixture,...data},1),null)
})
test('calendar rejects malformed distributions and keeps percentages nonnegative', () => {
  assert.deepEqual(calendarMarkets({'1X2':[.505,.495,0]}).probs,{h:51,d:49,a:0})
  assert.equal(calendarMarkets({'1X2':[0,0,0]}).probs,null)
  assert.equal(calendarMarkets({BTTS:[1,0]}).btts,0)
})
test('same general window on both sides, no mixing or missing-as-zero', () => {
  const team=(name,n)=>({name,samples:{'all-10':{form:{matches:10},metrics:{Korner:{average:0,sample_size:n}}}}})
  const get=(n,loading=false)=>buildInsights({teams:[team('A',5),team('B',n)]},loading).find(r=>r.title.startsWith('Korner'))
  assert.match(get(5).title,/Genel ortalama/)
  assert.match(get(4).title,/Yetersiz veri/)
  assert.match(get(4,true).title,/Güncelleniyor/)
})

const { analysisKey, loadAnalysis, saveAnalysis } = await load('analysis-cache')
test('cache separates filters and fixtures, expires by kickoff and tolerates blocked storage', () => {
  const store = new Map()
  const local = {setItem:(k,v)=>store.set(k,v),getItem:k=>store.get(k),removeItem:k=>store.delete(k)}
  const original = Object.getOwnPropertyDescriptor(globalThis,'localStorage')
  Object.defineProperty(globalThis,'localStorage',{value:local,configurable:true})
  try {
    const kickoff = Date.now()+60000
    const fixture = {id:'m',iso:'2026-12-19',leagueKey:'en.2',kickoff,home:{name:'A'},away:{name:'B'}}
    const key = analysisKey(fixture,'all-10')
    saveAnalysis(key,kickoff,{id:'m'})
    assert.equal(JSON.parse(store.get(key)).expires,kickoff)
    assert.deepEqual(loadAnalysis(key,v=>v.id==='m'),{id:'m'})
    assert.notEqual(key,analysisKey(fixture,'home-10'))
    assert.notEqual(key,analysisKey({...fixture,kickoff:kickoff+1},'all-10'))
    store.set(key,JSON.stringify({expires:Date.now()-1,value:{id:'m'}}))
    assert.equal(loadAnalysis(key,()=>true),undefined)
    local.setItem=()=>{throw Error('quota')}
    assert.doesNotThrow(()=>saveAnalysis(key,kickoff,{id:'m'}))
  } finally {
    if (original) Object.defineProperty(globalThis,'localStorage',original)
    else delete globalThis.localStorage
  }
})
