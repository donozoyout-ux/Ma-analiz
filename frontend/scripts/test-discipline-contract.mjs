import assert from 'node:assert/strict';
import {test} from 'node:test';
import {readFile} from 'node:fs/promises';
import ts from 'typescript';
const source=await readFile(new URL('../src/lib/discipline-contract.ts',import.meta.url),'utf8');
const js=ts.transpileModule(source,{compilerOptions:{module:ts.ModuleKind.ESNext}}).outputText;
const {safeSummary,safeMatches}=await import(`data:text/javascript;base64,${Buffer.from(js).toString('base64')}`);
const metric={sample:0,average_total:null,average_for:null,average_against:null};
const empty={source:'football-data.co.uk',match_count:0,verified_r2_partitions:0,
 archive_integrity:'NO_VERIFIED_ARCHIVE_ROWS',metrics:{corners:metric,yellows:metric,reds:metric}};
test('empty response preserves unavailable averages',()=>assert.equal(safeSummary(empty),true));
test('partial metrics and invented samples are refused',()=>{
 assert.equal(safeSummary({...empty,metrics:{...empty.metrics,reds:{sample:0}}}),false);
 assert.equal(safeSummary({...empty,metrics:{...empty.metrics,reds:{...metric,sample:2}}}),false);
 assert.equal(safeSummary({...empty,source:'unapproved'}),false);
});
const match={id:'synthetic-only',date:'2024-08-17',league_id:'de.bl1',season:'2024-2025',home_team:'TEST Home',away_team:'TEST Away',home_corners:0,away_corners:5,home_yellows:null,away_yellows:1,home_reds:null,away_reds:0};
test('missing red cards remain null and explicit zero is valid',()=>{
 assert.equal(safeMatches({items:[match],next_offset:null}),true);
 assert.equal(match.home_reds,null);assert.equal(match.away_reds,0);
});
test('bad scope, missing stats and invalid offsets are refused',()=>{
 for(const row of [{...match,league_id:'other'},{...match,season:'2023-2024'},{...match,home_reds:undefined},{...match,away_reds:101}])
  assert.equal(safeMatches({items:[row],next_offset:null}),false);
 assert.equal(safeMatches({items:[],next_offset:-20}),false);
});
