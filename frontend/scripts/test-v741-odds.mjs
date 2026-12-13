import test from 'node:test'
import assert from 'node:assert/strict'
import { observations, marketSnapshot, inRange } from '../src/lib/odds-history.ts'
const kickoff=Date.parse('2025-01-03T12:00:00Z')
const row=(stamp,odds)=>({observed_at:stamp,provider_last_polled_at:stamp,odds})
const rows=[row('2025-01-01T12:00:00Z',{home_win:2,draw:3.5,away_win:4}),
row('2025-01-02T12:00:00Z',{home_win:1.8,draw:3.8,away_win:4.5,under_25_goals:1.9,over_25_goals:2.1})]
test('same market normalization and observed prices',()=>{
 const q=marketSnapshot(rows,'1x2',['1','X','2'])
 assert.deepEqual(q.first,[2,3.5,4])
 assert.deepEqual(q.current,[1.8,3.8,4.5])
 assert.ok(Math.abs(q.normalized.reduce((a,b)=>a+b,0)-1)<1e-10)
 assert.equal(marketSnapshot(rows,'1x2',['2','X','1']),null)
 assert.equal(marketSnapshot(rows,'cornersNone',['Alt','Üst']),null)
 assert.deepEqual(marketSnapshot(rows,'o25',['Alt','Üst']).current,[1.9,2.1])
})
test('missing latest value is never replaced with an old quote',()=>{
 const r=[...rows,row('2025-01-02T14:00:00Z',{home_win:1.9,draw:null,away_win:1})]
 const q=marketSnapshot(r,'1x2',['1','X','2'])
 assert.deepEqual(q.current,[1.9,null,null])
 assert.equal(q.normalized,null)
 assert.equal(inRange(r,'6').length,2)
})
test('history fails closed on invalid kickoff, future and unordered times',()=>{
 const h={status:'AVAILABLE',source:'bzzoiro_consensus',kickoff:new Date(kickoff).toISOString(),observations:rows}
 assert.deepEqual(observations(h,kickoff),rows)
 assert.deepEqual(observations(h,kickoff+1),[])
 assert.deepEqual(observations({...h,observations:[...rows].reverse()},kickoff),[])
 assert.deepEqual(observations({...h,observations:[row(h.kickoff,{home_win:2})]},kickoff),[])
 assert.deepEqual(observations({...h,status:'NO_PIN'},kickoff),[])
})
