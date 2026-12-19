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

const paper=await moduleUrl('../src/lib/paper-coupon.ts',{"'./odds-list'":JSON.stringify(odds)})
const { marketOffers, offerId, pricedRows, addCredit, funded, moneyInput, decimalOdds, availableFixtures, makePick, estimate, balance, addTicket, readWallet, settleWallet, accuracy, chance, combine, ratedRows, chronologicalExample }=await import(await moduleUrl('../src/lib/virtual-wallet.ts',{"'./paper-coupon'":JSON.stringify(paper),"'./odds-list'":JSON.stringify(odds)}))
test('virtual wallet separates user-entered scenario odds from verified market observations',()=>{
  const f=fixture('a')
  assert.equal(makePick(f,'1X2',0,now),null)
  const obs={observed_at:'2026-12-15T10:00:00Z',provider_last_polled_at:'2026-12-15T09:59:00Z',odds:{home_win:1.8}}
  const source={...f,odds_summary:{first:obs,latest:obs,observations:1,distinct_polls:1}}
  assert.equal(makePick(source,'1X2',0,now).source,'observed')
  assert.equal(makePick(source,'1X2',0,now).odds,1.8)
  const manual=makePick(f,'1X2',0,now,'1,75')
  assert.equal(manual.source,'manual')
  assert.equal(manual.observedAt,null)
  assert.equal(manual.odds,1.75)
  assert.equal(makePick(f,'1X2',0,now,'1'),null)
  assert.equal(makePick({...f,score:[0,0]},'1X2',0,now,'2'),null)
  assert.equal(availableFixtures([f,f],now).length,0)
  assert.equal(chronologicalExample([f,fixture('b')],now).length,0)
})
test('virtual TL arithmetic, balance, and local schema fail closed',()=>{
  assert.equal(moneyInput('100,50'),10050)
  for (const invalid of ['-1','0','1e4','Infinity','1.001','1000001'])assert.equal(moneyInput(invalid),null)
  assert.equal(decimalOdds('NaN'),null)
  const p=makePick(fixture('a'),'1X2',0,now,'1.80')
  const q=makePick(fixture('b'),'BTTS',1,now,'2.10')
  assert.deepEqual(estimate([p,q],10000,now),{totalOdds:3.78,gross:37800,net:27800})
  assert.equal(estimate([p,p],10000,now),null)
  assert.equal(estimate([p],10000,Date.parse(kickoff)),null)
  const w={initial:100000,tickets:[]}
  const t={id:'v1',createdAt:now,stake:10000,picks:[p,q],result:'pending'}
  const next=addTicket(w,t)
  assert.equal(balance(next),90000)
  assert.equal(addTicket(next,t),null)
  assert.equal(addTicket(w,{...t,stake:100001}),null)
  assert.deepEqual(readWallet(JSON.stringify(next)),next)
  assert.equal(readWallet(JSON.stringify({...next,initial:1})),null)
  assert.equal(readWallet('{"bad":true}'),null)
})
test('verified settlement credits once and does not infer from unsigned or missing results',()=>{
 const p=makePick(fixture('a'),'1X2',0,now,'1.8')
 const q=makePick(fixture('b'),'BTTS',1,now,'2.1')
 const w=addTicket({initial:100000,tickets:[]},{id:'v1',createdAt:now,stake:10000,picks:[p,q],result:'pending'})
 const later=Date.parse(kickoff)+3600000
 const a={...forecast('a'),evaluation:{'1X2':{status:'correct',actual:0,verified:true}}}
 const b={...forecast('b'),evaluation:{BTTS:{status:'correct',actual:1,verified:true}}}
 const partial=settleWallet(w,[a],later)
 assert.equal(partial.tickets[0].result,'pending')
 assert.equal(partial.tickets[0].picks[0].outcome,'won')
 assert.equal(settleWallet(partial,[b],later).tickets[0].result,'won')
 assert.equal(settleWallet(w,[a,{...b,publishable:true}],later).tickets[0].result,'pending')
 assert.equal(settleWallet(w,[a,{...b,home_team:'different'}],later).tickets[0].result,'pending')
 assert.equal(settleWallet(w,[a,b],now),w)
 const won=settleWallet(w,[a,b],later)
 assert.equal(won.tickets[0].result,'won')
 assert.equal(balance(won),127800)
 assert.equal(settleWallet(won,[a,b],later),won)
 const lost=settleWallet(w,[{...a,evaluation:{'1X2':{status:'incorrect',actual:2,verified:true}}}],later)
 assert.equal(lost.tickets[0].result,'lost')
 assert.equal(balance(lost),90000)
})

test('real consensus market field order, manual overrides and chronological examples',()=>{
  const stamp='2026-12-15T11:00:00Z'
  const point={observed_at:stamp,provider_last_polled_at:stamp,odds:{
    home_win:1.87, draw:3.15, away_win:4.25, under_25_goals:1.78, over_25_goals:2.12, btts_yes:1.88, btts_no:1.92}}
  const a={...fixture('a'),odds_summary:{first:point,latest:point,observations:1,distinct_polls:1}}
  const b={...fixture('b'),odds_summary:a.odds_summary}
  for(const [market,expected] of [['1X2',[1.87,3.15,4.25]],['OVER_2_5',[1.78,2.12]],['BTTS',[1.92,1.88]]]){
    expected.forEach((value,index)=>assert.equal(makePick(a,market,index,now).odds,value))
  }
  assert.equal(makePick(a,'1X2',0,now,'1,66').source,'manual')
  assert.equal(makePick(a,'1X2',0,now,'1,66').odds,1.66)
  assert.equal(makePick(a,'CORNERS_OVER_9.5',0,now),null)
  assert.equal(makePick(a,'YELLOW_CARDS_OVER_3.5',1,now),null)
  const example=chronologicalExample([a,b],now)
  assert.equal(example.length,2)
  assert.equal(estimate(example,10000,now).gross,34969)
})

test('settled rate excludes pending tickets and source results require exact identity',()=>{
  assert.equal(accuracy(['pending']).rate,null)
  assert.deepEqual(accuracy(['won','lost','pending']),{won:1,lost:1,pending:1,rate:.5})
  const p=makePick(fixture('a'),'1X2',1,now,'3')
  const w=addTicket({initial:100000,tickets:[]},{id:'v1',createdAt:now,stake:10000,picks:[p],result:'pending'})
  const f={...p,kickoff,score:[0,0],source:'BZZOIRO_FINAL'}
  const later=Date.parse(kickoff)+11000000
  assert.equal(settleWallet(w,[],later,[{...f,league:'other'}]),w)
  assert.equal(settleWallet(w,[],later,[{...f,score:[null,null]}]),w)
  assert.equal(settleWallet(w,[],now,[f]),w)
  const win=settleWallet(w,[],later,[f])
  assert.equal(win.tickets[0].result,'won')
  assert.equal(balance(win),120000)
  assert.equal(settleWallet(win,[],later,[f]),win)
})
test('model filters reject small samples and bad counts, no duplicate match',()=>{
  const stamp='2026-12-15T11:00:00Z'
  const point={observed_at:stamp,provider_last_polled_at:stamp,odds:{home_win:2,draw:3,away_win:4}}
  const fs=['a','b'].map(k=>({...fixture(k),odds_summary:{first:point,latest:point,observations:1,distinct_polls:1}}))
  const ms=fs.map(f=>({id:f.id,home:f.home_team,away:f.away_team,league:f.league_id,kickoff,sample:[5,8],latest:['2026-12-10','2026-12-09'],simulation:{trials:10000,outcomes:[5000,3000,2000],over25:4000,btts:4500}}))
  const groups=ratedRows(fs,ms,now)
  assert.equal(groups.length,2)
  assert.equal(chance(combine(groups,2,4)),.25)
  assert.equal(combine(groups,3,5).length,0)
  assert.equal(ratedRows(fs,[{...ms[0],sample:[4,10]}],now).length,0)
  assert.equal(ratedRows(fs,[{...ms[0],simulation:{...ms[0].simulation,outcomes:[99,0,1]}}],now).length,0)
})

test('repeat virtual credits preserve existing tickets, zero balance and net results',()=>{
  const first=addCredit(readWallet(null),10000)
  const p=makePick(fixture('a'),'1X2',0,now,'1.80')
  const old=addTicket(first,{id:'v1',createdAt:now,stake:10000,picks:[p],result:'pending'})
  assert.equal(balance(old),0)
  const next=addCredit(addCredit(old,moneyInput('25,50')),100)
  assert.deepEqual(next.tickets,old.tickets)
  assert.equal(balance(next),2650)
  assert.equal(balance(next)+10000-funded(next),0)
  assert.deepEqual(readWallet(JSON.stringify(next)),next)
  const lost={...next,tickets:[{...next.tickets[0],result:'lost'}]}
  const topped=addCredit(lost,10000)
  assert.equal(balance(topped)-funded(topped),-10000)
  for(const bad of [0,-1,1.5,NaN,100000001])assert.equal(addCredit(next,bad),null)
  assert.equal(readWallet(JSON.stringify({...next,added:-1})),null)
})

test('all wizard markets support prices, identity checks, and verified settlement',()=>{
  const f=fixture('all')
  const metrics=Object.fromEntries(['half_goals','second_goals','corners','half_corners','second_corners',
    'home_corners','away_corners','yellow','red','half_red','half_yellow','cards'].map(k=>[k,
    {n:6,both:0.5,...Object.fromEntries(Array.from({length:11},(_,n)=>['over'+n,.5]))}]))
  const m={id:f.id,league:f.league_id,home:f.home_team,away:f.away_team,kickoff,
    sample:[6,6],latest:['2026-12-01','2026-12-02'],metrics:[metrics,metrics],
    simulation:{trials:10000,outcomes:[6000,2000,2000],over15:7000,over25:5000,over35:2500,
      btts:4500,home_by_two:3000,away_by_two:1000,top:[{score:[3,1],count:900}]}}
  const final={id:f.id,home:m.home,away:m.away,league:m.league,kickoff,score:[3,1],half:[1,0],
    corners:[6,4],half_corners:[3,1],yellow:[2,2],red:[0,0],half_yellow:[0,1],half_red:[0,0],source:'BZZOIRO_FINAL'}
  const expected={'1X2':0,HOME_MARGIN:1,AWAY_MARGIN:0,SCORE:34,OVER_1_5:1,OVER_2_5:1,OVER_3_5:1,BTTS:1,
    HALF_GOALS_05:1,HALF_GOALS_15:0,HALF_BTTS:0,SECOND_GOALS_05:1,SECOND_GOALS_15:1,SECOND_BTTS:1,
    'CORNERS_OVER_8.5':1,'CORNERS_OVER_9.5':1,'CORNERS_OVER_10.5':0,HOME_CORNERS_45:1,AWAY_CORNERS_45:0,
    HALF_CORNERS_35:1,HALF_CORNERS_45:0,SECOND_CORNERS_45:1,'YELLOW_CARDS_OVER_3.5':1,
    'YELLOW_CARDS_OVER_4.5':0,'RED_CARDS_OVER_0.5':0,HALF_YELLOW_05:1,HALF_YELLOW_15:0,HALF_RED_05:0,
    CARDS_35:1,CARDS_45:0,CARDS_55:0}
  const offers=marketOffers([f],[m],now)
  assert.deepEqual(new Set(offers.map(o=>o.market)),new Set(Object.keys(expected)))
  assert.deepEqual(pricedRows(offers,now),[])
  const [picks]=pricedRows(offers,now,Object.fromEntries(offers.map(o=>[offerId(o),'1,80'])))
  const settle=(pick,row)=>settleWallet(addTicket({initial:1000,tickets:[]},
    {id:'one',stake:100,createdAt:now,result:'pending',picks:[pick]}),[],Date.parse(kickoff)+14400000,[row]).tickets[0].result
  for(const pick of picks){
    assert.equal(settle(pick,final),expected[pick.market]===pick.index?'won':'lost',pick.market)
    assert.equal(settle(pick,{...final,home:'X'}),'pending')
  }
  assert.equal(settle(picks.find(p=>p.market==='CARDS_35'),{...final,red:undefined}),'pending')
  assert.equal(settle(picks.find(p=>p.market==='HALF_GOALS_05'),{...final,half:[4,0]}),'pending')
  assert.deepEqual(marketOffers([f],[{...m,metrics:[metrics,{corners:{n:4,over9:1}}]}],now,'CORNERS_OVER_9.5'),[])
  const point={observed_at:'2026-12-15T11:00:00Z',provider_last_polled_at:'2026-12-15T11:00:00Z',
    odds:{under_15_goals:2,over_15_goals:1.6,under_35_goals:1.3,over_35_goals:3}}
  const [observed]=ratedRows([{...f,odds_summary:{first:point,latest:point,observations:1,distinct_polls:1}}],[m],now)
  assert.deepEqual(observed.map(p=>p.odds),[2,1.6,1.3,3])
})

test('odds list limits each quick filter to its own verified field',async()=>{
  const {hasQuote,quickFields}=await import(odds)
  const fields=['home_win','draw','away_win','over_15_goals','over_25_goals','btts_yes']
  assert.deepEqual(Object.values(quickFields),fields)
  for(const [key,field] of Object.entries(quickFields)){
    for(const candidate of fields){
      const obs={odds:{[candidate]:1.9}}
      assert.equal(hasQuote({first:obs,latest:obs},key),field===candidate)
    }
    assert.equal(hasQuote(null,key),false)
  }
})
test('odds history filters require both teams and preserve a real zero',async()=>{
  const {historyRate}=await import(odds)
  const match={id:'a',home:{name:'A'},away:{name:'B'},iso:'2026-12-15',leagueKey:'en.2',kickoff:Date.parse(kickoff),status:'yaklasan'}
  const team={half_goals:{n:5,over0:.8},half_corners:{n:6,over3:.5},corners:{n:10,over9:0}}
  const item={id:'a',home:'A',away:'B',league:'en.2',kickoff,sample:[10,10],latest:['2026-12-01','2026-12-02'],metrics:[team,team]}
  assert.equal(historyRate(match,[item],'half_goals',0,now).rate,.8)
  assert.equal(historyRate(match,[item],'half_corners',3,now).rate,.5)
  assert.equal(historyRate(match,[item],'corners',9,now).rate,0)
  assert.equal(historyRate(match,[item],'corners',8,now),null)
  for(const change of [{home:'Other'},{metrics:[team,{corners:{n:4,over9:.5}}]},{latest:[match.iso,match.iso]}]){
    assert.equal(historyRate(match,[{...item,...change}],'corners',9,now),null)
  }
})
