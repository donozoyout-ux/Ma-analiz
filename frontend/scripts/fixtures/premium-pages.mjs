// UI-only fixtures. Not imported into src, never a production fallback.
export const clock = '2026-11-25T12:00:00Z';
export const uid = 'a1111111-1111-4111-8111-111111111111';
const source = {name:'OpenLigaDB',licence:'ODbL-1.0',licence_url:'https://opendatacommons.org/licenses/odbl/1-0/',attribution:'SENTETİK UI TESTİ · OpenLigaDB atıf görünümü; gerçek maç verisi değildir.'};
export const match = {id:uid,home_team:'SENTETİK Ev Takımı',away_team:'SENTETİK Konuk Takımı',league_id:'de.bl1',league_name:'Bundesliga',season:'2026-2027',start_time:'2026-11-25T10:00:00Z',status:'FINISHED',storage:'POSTGRESQL',last_updated_at:'2026-11-25T11:40:00Z',source,statistics:[],analysis_summary:null,result:{home_score:1,away_score:1,status:'FINAL',verified_at:'2026-11-25T11:30:00Z'}};
export const history = {...match,storage:'R2',archive_verified_at:clock};
export const routes = ['/', '/matches', '/matches?tab=odds', '/matches/'+uid, '/matches/'+uid+'?source=history', '/predictions', '/predictions?tab=coupons', '/analysis', '/analysis?tab=lessons', '/archive', '/archive?tab=storage', '/management', '/management?tab=settings', '/odds', '/coupons', '/performance', '/lessons', '/storage', '/system', '/settings', '/premium-ui-not-found'];
export function fixture(url, mode) {
 const path=url.pathname;
 if(mode==='error')return {status:503,body:{detail:'SYNTHETIC_UNAVAILABLE'}};
 if(path==='/api/v1/source-bulletin') return {body:{matches:mode==='empty'?[]:[{id:'openligadb:synthetic',provider_match_id:'synthetic',league_id:'de.bl1',league_name:'Bundesliga',home_team:'SENTETİK Ev Takımı',away_team:'SENTETİK Konuk Takımı',start_time:'2026-11-25T18:00:00Z',status:'SCHEDULED',score:null,source:'OpenLigaDB'}],available_leagues:['de.bl1'],failures:[],window_start:'2026-11-22',window_end:'2026-12-02',last_observed_at:clock,live_guaranteed:false}};
 if(path==='/api/v1/league/performance/team-performance')return {body:{league_id:url.searchParams.get('league'),season:url.searchParams.get('season'),team:url.searchParams.get('team'),played:1,wins:0,draws:1,losses:0,goals_for:1,goals_against:1,goal_difference:0,home_played:1,home_wins:0,away_played:0,away_wins:0,form:['D'],warnings:[]}};
 if(path==='/api/v1/bundesliga/team-performance')return {body:{team:'SENTETİK takım',played:1,wins:0,draws:1,losses:0,goals_for:1,goals_against:1,goal_difference:0,home_played:1,home_wins:0,away_played:0,away_wins:0,form:['D'],warnings:[]}};
 if(path==='/api/v1/health')return {body:{status:'degraded',database:'NOT_CONFIGURED',database_schema:'NOT_VERIFIED',r2:'NOT_CONFIGURED',worker:'NOT_RUN',archive:'NOT_RUN',telegram:'NOT_CONFIGURED',services:{provider:'NOT_CONFIGURED',goaloo:'NOT_CONFIGURED',sportmonks:'NOT_CONFIGURED',odds:'NOT_CONFIGURED',historical_data:'NOT_CONFIGURED',scanner:'NOT_CONFIGURED',groq:'NOT_CONFIGURED'}}};
 if(path==='/api/v1/storage')return {body:{postgres:{status:'NOT_CONFIGURED',bytes:null,thresholds_mb:{normal:300,warning:500,high:750,critical:750},largest_tables:[]},r2:{status:'NOT_CONFIGURED',bytes:null,object_count:null,daily_growth_bytes:null}}};
 if(path==='/api/v1/match-center') {
  let items=mode==='empty'?[]:[url.searchParams.get('source')==='history'?history:match];
  if(url.searchParams.get('team') && !match.home_team.toLocaleLowerCase('tr').includes(url.searchParams.get('team').toLocaleLowerCase('tr')))items=[];
  if(url.searchParams.get('day') && url.searchParams.get('day')!=='2026-11-25')items=[];
  if(url.searchParams.get('league') && url.searchParams.get('league')!=='de.bl1')items=[];
  return {body:{items,next_cursor:null,as_of:clock,history_status:url.searchParams.get('source')==='history'?'VERIFIED':'NOT_READ',warnings:[],scope:{scanned:items.length,limit:12,start_utc:'2026-10-25T21:00:00Z',end_utc:'2026-11-25T21:00:00Z'}}};
 }
 if(path.startsWith('/api/v1/match-center/'))return path.endsWith(uid)?{body:url.searchParams.get('source')==='history'?history:match}:{status:404,body:{detail:'MATCH_NOT_FOUND'}};
 if(path==='/api/v1/matches')return {body:mode==='empty'?[]:[match]};
 if(path.startsWith('/api/v1/matches/'))return {body:{...match,odds_summary:[],live_odds:[]}};
 if(path==='/api/v1/archive/r2/european-leagues'){
  const league=url.searchParams.get('league'),season=url.searchParams.get('season'),score=url.searchParams.get('score_status');
  const scored={id:'synthetic-scored',date:'2025-08-08',home_team:match.home_team,away_team:match.away_team,round:'1',regulation:[1,1],archive_status:'SOURCE_SCORE_REPORTED'};
  const unscored={...scored,id:'synthetic-unscored',regulation:null,archive_status:'NO_SOURCE_SCORE'};
  const matches=mode==='empty'?[]:score==='scored'?[scored]:score==='unscored'?[unscored]:[scored,unscored];
  return {body:{league,season,source:'R2',published:true,total:matches.length,page:1,page_size:25,matches}};
 }
 if(path==='/api/v1/analysis/r2/teams')return {body:{teams:[match.home_team,match.away_team],fixtures:[{id:uid,date:'2026-11-25',home_team:match.home_team,away_team:match.away_team}]}};
 if(path==='/api/v1/archive/r2/upcoming-fixtures'){
  const day=url.searchParams.get('day');
  const future=new Date(Date.parse(day+'T12:00:00Z')+4*86400000).toISOString().slice(0,10);
  return {body:{day,days:Number(url.searchParams.get('days')),failures:[],blocked_leagues:[],matches:mode==='empty'?[]:[
   {id:'synthetic-upcoming-la-liga',league_id:'es.1',league_name:'La Liga',
    home_team:'SENTETİK Madrid',away_team:'SENTETİK Sevilla',date:future,
    kickoff_time:null,score:null,status:'FIXTURE_ONLY'},
   {id:'synthetic-upcoming-premier',league_id:'en.pl',league_name:'Premier League',
    home_team:'SENTETİK London',away_team:'SENTETİK Liverpool',date:future,
    kickoff_time:null,score:null,status:'FIXTURE_ONLY'}].filter(row=>
      url.searchParams.get('league')==='all'||row.league_id===url.searchParams.get('league'))}};
 }
 if(path==='/api/v1/archive/r2/daily-fixtures'){
  const day=url.searchParams.get('day');
  return {body:{day,season:'2026-2027',failures:[],blocked_leagues:[],matches:mode==='empty'?[]:[
   {id:'synthetic-daily-v3',league_id:'de.bl1',league_name:'Bundesliga',home_team:match.home_team,
    away_team:match.away_team,date:day,kickoff_time:null,score:null,status:'FIXTURE_ONLY'},
   {id:'synthetic-la-liga-fixture',league_id:'es.1',league_name:'La Liga',home_team:'SENTETİK Madrid',
    away_team:'SENTETİK Sevilla',date:day,kickoff_time:null,score:null,status:'FIXTURE_ONLY'}]}};
 }
 if(path==='/api/v1/analysis/r2/compare'){
  const coverage=[match.home_team,match.away_team].map(team=>({team,sample:4,unscored:1,not_available_at_cutoff:0}));
  const window={matches:4,first_date:'2026-08-22',last_date:'2026-09-19',
   status:'INSUFFICIENT_DATA',form:['W','L','D','W'],goals_for:3,goals_against:1};
  const profiles=coverage.map((team,index)=>({...team,windows:{5:window,10:window,20:window},
   home:{matches:2,points_per_match:2},away:{matches:2,points_per_match:1},
   technical:index===0?{status:'AVAILABLE',metrics:{corners_for:{average:6,matches:2},corners_against:{average:0,matches:2},
    yellow_cards:{average:1,matches:1}}}:{status:'NOT_AVAILABLE'}}));
  return {body:{status:'INSUFFICIENT_DATA',cutoff:clock,reference_cutoff:clock,coverage,profiles,
   rule_version:'form-points-v1',minimum_matches:5,unavailable_seasons:[],fixture_in_archive:true}};
 }
 if(path==='/api/v1/analysis/v2/match-comparison'||path==='/api/v1/analysis/v3/daily-match'){
  const historical=url.searchParams.get('mode')==='historical';
  const sample={matches:5,first_date:'2025-04-01',last_date:'2025-05-01',latest_observation:clock,
   source_urls:[],wins:2,draws:2,losses:1,points_per_match:1.6,form:['W','D','L','W','D']};
  const rate={hits:3,matches:5,rate:.6};
  const team=name=>({team:name,form:sample,home:sample,away:sample,windows:{5:sample,10:sample,20:sample},
   coverage:{requested:5,unscored:1,unproven:0},
   goal_trends:{...sample,total_goals:{'2.5':{over:rate,under:{...rate,hits:2,rate:.4}}},
    both_teams_score:{yes:rate,no:rate},team_goals_over:{'0.5':rate},half_time:{status:'NOT_AVAILABLE'}}});
  const weights={form:.3,venue:.3,attack:.2,defense:.2};
  const components={form:50,venue:50,attack:50,defense:50};
  return {body:{status:historical?'INSUFFICIENT_TEMPORAL_EVIDENCE':'AVAILABLE',
   mode:historical?'historical':'current',cutoff:clock,teams:[team(match.home_team),team(match.away_team)],
   assessment:historical?null:{advantage:'NET_AVANTAJ_YOK',scores:[50,50],weights,components:[components,components],stronger_indicators:[[],[]],gap:0,edge_threshold:5}}};
 }
 if(path==='/api/v1/analysis/v3/probabilities')return {body:{status:'INSUFFICIENT_TEMPORAL_EVIDENCE',
  model_version:'venue-poisson-v3.1',observation_cutoff:clock,match:{home_team:match.home_team,
   away_team:match.away_team,date:url.searchParams.get('day')},sample_size:null,source_evidence:{}}};
 if(path==='/api/v1/analysis/v3/model-evaluation')return {body:{status:'NOT_EVALUABLE',sample_size:100,
  evaluated:0,model_version:'venue-poisson-v3.1',excluded:{MISSING_PREMATCH_PUBLICATION:100}}};
 if(path.startsWith('/api/v1/analysis/'))return {body:null};
 if(mode==='empty')return {body:[]};
 if(path==='/api/v1/predictions/daily')return {body:{
  status:mode==='empty'?'NO_ELIGIBLE_FIXTURES':'AVAILABLE',ai_configured:false,published:[],
  statistical:mode==='empty'?[]:[{match_id:uid,day:'2026-11-25',league:match.league_id,season:match.season,
   league_name:match.league_name,home_team:match.home_team,away_team:match.away_team,kickoff:null,
   model_version:'fixture-poisson',source_revision:'abcdef0123456789',status:'MODEL_NOT_CALIBRATED',
   risk:'LIMITED_DATA',publication_status:'UNPUBLISHED',publication_receipt:null,
   coverage:{league:45,home:6,away:6},markets:{},ai:{status:'AI_UNAVAILABLE'}}]}};
 if(path==='/api/v1/predictions')return {body:[{id:'synthetic-prediction',match_id:uid,created_at:clock,analysis_timestamp:clock,published_at:null,market:'MATCH_RESULT',selection:'HOME',probability:.5,confidence:.5,model_version:'SENTETİK-TEST',evidence_status:'NOT_VERIFIED',status:'PENDING',settled_at:null}]};
 if(path==='/api/v1/performance')return {body:[{date:'2026-11-25',predictions:2,wins:1,losses:1,hit_rate:.5,paper_pl:null}]};
 if(path==='/api/v1/coupons')return {body:[{id:'synthetic-coupon',created_at:clock,type:'PAPER_PENDING',total_odds:null,confidence:null,status:'PENDING',items:[]}]};
 if(path==='/api/v1/lessons')return {body:[{id:'synthetic-lesson',date:'2026-11-25',category:'PROPOSAL',title:'SENTETİK eğitim kaydı',summary:'Yalnız tablo yerleşimi testi.',recommendation:'Gerçek işlem yapılmaz.',confidence:null,status:'PENDING'}]};
 return {body:[]};
}
