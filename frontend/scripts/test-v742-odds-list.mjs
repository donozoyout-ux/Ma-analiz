import test from 'node:test'
import assert from 'node:assert/strict'
import {validSummary,quote,movers} from '../src/lib/odds-list.ts'
const kickoff=Date.parse('2025-01-03T12:00:00Z')
const point=(at,odds,poll=at)=>({observed_at:at,provider_last_polled_at:poll,odds})
const first=point('2025-01-01T12:00:00Z',{home_win:2,draw:3.5,away_win:4,btts_yes:1.9,btts_no:2.0})
const latest=point('2025-01-02T12:00:00Z',{home_win:1.8,draw:3.5,away_win:4.4,btts_yes:null,btts_no:2.2})
const summary={first,latest,observations:2,distinct_polls:2}
test('rank only valid distinct provider polls in selected market',()=>{
  const m={id:'a',kickoff,oddsSummary:summary}
  const one={id:'b',kickoff,oddsSummary:{first,latest:first,observations:1,distinct_polls:1}}
  const result=movers([m,one],'ms')
  assert.equal(result.down.length,1)
  assert.equal(result.up.length,1)
  assert.ok(Math.abs(result.down[0].change+10)<1e-9)
  assert.ok(Math.abs(result.up[0].change-10)<1e-9)
  assert.equal(movers([m,one],'kg').down.length,0)
  assert.equal(movers([m,one],'kg').up[0].field,'btts_no')
})
test('single and repeated polls show prices, not movement',()=>{
  const s={first,latest:{...first,observed_at:latest.observed_at},observations:2,distinct_polls:1}
  assert.ok(validSummary(s,kickoff))
  assert.deepEqual(quote(s,'home_win'),{first:2,latest:2,change:null})
  assert.equal(validSummary({...s,latest:{...s.latest,odds:{home_win:1.8}}},kickoff),null)
  assert.deepEqual(quote(summary,'btts_yes'),{first:1.9,latest:null,change:null})
})
test('reject incorrect times and counts',()=>{
  assert.equal(validSummary(summary,Date.parse(latest.observed_at)),null)
  assert.equal(validSummary({...summary,observations:1},kickoff),null)
  assert.equal(validSummary({...summary,latest:first},kickoff),null)
  assert.equal(validSummary({...summary,distinct_polls:0},kickoff),null)
})
