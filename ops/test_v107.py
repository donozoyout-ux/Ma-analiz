import copy
import io
import unittest
from datetime import datetime, timedelta, timezone
from uuid import NAMESPACE_URL, uuid5
from unittest.mock import patch
import v107 as v

NOW=datetime(2026,12,19,11,tzinfo=v.IST)
ID='11111111-1111-1111-1111-111111111111'
F=dict(id=ID,home_team='Ev',away_team='Dep',league_id='en.2',date='2026-12-19',status='NOT_STARTED',
       kickoff_time=(NOW+timedelta(hours=1)).isoformat(),calendar_model={'probabilities':{
           '1X2':[.51,.29,.20],'OVER_2.5':[.3,.7],'BTTS':[.6,.4]}})


class Store:
    class exceptions:
        class NoSuchKey(Exception): pass
    def __init__(self):
        self.docs={}
    def list_objects_v2(self, Bucket, Prefix, MaxKeys):
        return {'Contents':[{'Key':k} for k in sorted(self.docs) if k.startswith(Prefix)][:MaxKeys]}
    def get_object(self,Bucket,Key):
        if Key not in self.docs:
            raise self.exceptions.NoSuchKey()
        d=self.docs[Key]
        return dict(Body=io.BytesIO(d['Body']),Metadata=d['Metadata'])
    def put_object(self,**kw):
        assert kw['IfNoneMatch']=='*' and kw['Key'].startswith('v107/') and kw['Bucket']==v.BUCKET
        assert kw['Key'] not in self.docs
        self.docs[kw['Key']]=kw


class Tests(unittest.TestCase):
    def test_calendar(self):
        f=dict(F,league_id="tr.1",calendar_fixture=True,status="FINISHED",score=[0,0])
        rows={}
        v.capture(rows,[dict(F,league_id="tr.1")],[],NOW)
        finals=v.calendar_finals([f],F["date"])
        self.assertFalse(v.result(rows[ID],finals[ID],NOW+timedelta(hours=5))["won"])
        for change in [dict(status="LIVE"),dict(schedule_conflict=True),dict(calendar_fixture=False),dict(score=None)]:
            self.assertFalse(v.calendar_finals([dict(f,**change)],F["date"]))
        self.assertFalse(v.calendar_finals([f,f],F["date"]))

    def test_fixture_uid(self):
        # Regression anchor: verified against the live report row for
        # Bzzoiro event 216084 (Beşiktaş JK - Çaykur Rizespor, 2026-12-20).
        self.assertEqual(v.fixture_uid(216084), 'f55bffb9-b7da-55c9-8d0c-9cea7220b9c6')
        self.assertEqual(v.fixture_uid(216084),
                         str(uuid5(NAMESPACE_URL, 'ma-analiz/bzzoiro/match/216084')))

    def test_tr_settle(self):
        kick=NOW-timedelta(hours=5)
        base=dict(id=ID,league='tr.1',home='Ev',away='Dep',day='2026-12-19',
                  kickoff=kick.isoformat(),locked=(NOW-timedelta(hours=6)).isoformat(),
                  primary=dict(market='1X2',index=0,percent=60))
        finals={ID:dict(id=ID,league='tr.1',home='Ev',away='Dep',
                        kickoff=kick.astimezone(timezone.utc).isoformat(),
                        score=[2,0],source='BZZOIRO_FINAL')}
        row=dict(base)
        with patch.object(v,'tr_finals',lambda day,token:finals if day=='2026-12-19' else {}):
            self.assertEqual(v.settle_tr([row],NOW,'tok'),1)
            self.assertTrue(row['result']['won'])
        # No token / no finals -> stays pending; identity mismatch -> stays pending.
        row2=dict(base); row3=dict(base,home='Wrong')
        with patch.object(v,'tr_finals',lambda day,token:{}):
            self.assertEqual(v.settle_tr([row2],NOW,''),0)
            self.assertNotIn('result',row2)
        with patch.object(v,'tr_finals',lambda day,token:finals):
            self.assertEqual(v.settle_tr([row3],NOW,'tok'),0)
            self.assertNotIn('result',row3)
        # Only the two most recent eligible days are queried per run.
        calls=[]
        older=[dict(base,day='2026-12-17',kickoff=(NOW-timedelta(hours=48)).isoformat(),
                    locked=(NOW-timedelta(hours=49)).isoformat()),
               dict(base,day='2026-12-18',kickoff=(NOW-timedelta(hours=36)).isoformat(),
                    locked=(NOW-timedelta(hours=37)).isoformat()),
               dict(base,day='2026-12-19',kickoff=(NOW-timedelta(hours=5)).isoformat(),
                    locked=(NOW-timedelta(hours=6)).isoformat())]
        with patch.object(v,'tr_finals',lambda day,token:(calls.append(day),{})[1]):
            self.assertEqual(v.settle_tr(older,NOW,'tok'),0)
        self.assertEqual(calls,['2026-12-18','2026-12-19'])
        # Rows too young (kickoff+3h not reached) are never queried.
        young=dict(base,kickoff=(NOW-timedelta(minutes=90)).isoformat(),
                   locked=(NOW-timedelta(hours=2)).isoformat())
        calls.clear()
        with patch.object(v,'tr_finals',lambda day,token:(calls.append(day),{})[1]):
            self.assertEqual(v.settle_tr([young],NOW,'tok'),0)
        self.assertEqual(calls,[])

    def test_snapshot(self):
        d=F["date"]
        report=dict(id=ID,day=d,teams=["Ev","Dep"],cutoff=d,state="READY",metrics=[{},{}],sample=[10,10],technical="LOADING")
        with patch.object(v,"datetime",wraps=datetime) as clock:
            clock.now.return_value=NOW
            for change in [dict(state="EXPANDING"),dict(id="other"),dict(publishable=True),dict(cutoff="other")]:
                self.assertIsNone(v.snapshot(F,lambda path:dict(report,**change)))
            row=v.snapshot(F,lambda path:report)
            self.assertEqual(row["report"]["technical"],"IDLE")
            s=Store()
            key="v107/analysis/"+d+"/1234567890123.json.gz"
            v.create(s,key,row)
            self.assertEqual(v.read(s,key),row)
            clock.now.return_value=NOW+timedelta(hours=1)
            self.assertIsNone(v.snapshot(F,lambda path:report))

    def test_lock(self):
        rows={}
        v.capture(rows,[F,F],[],NOW)
        v.capture(rows,[F],[],NOW+timedelta(hours=1))
        self.assertFalse(rows)
        v.capture(rows,[F],[],NOW)
        row=copy.deepcopy(rows[ID])
        self.assertEqual(row['primary'],dict(market='OVER_2_5',index=1,percent=70))
        self.assertEqual(len(row['alternatives']),2)
        v.capture(rows,[dict(F,away_team='X')],[],NOW+timedelta(minutes=1))
        self.assertEqual(row,rows[ID])
        end=NOW+timedelta(hours=5)
        final=dict(row,source='BZZOIRO_FINAL',score=[2,1])
        self.assertIsNone(v.result(row,final,NOW))
        self.assertIsNone(v.result(row,dict(final,id='wrong'),end))
        self.assertIsNone(v.result(row,dict(final,score=[None,1]),end))
        row['result']=v.result(row,final,end)
        period=v.summary({ID:row},{row['day']:[row]},NOW.date())['7']
        self.assertEqual(period['overall'],dict(correct=1,incorrect=0,pending=0))
        self.assertEqual(period['coupons']['correct'],1)

    def test_simulation(self):
        model=dict(league='en.2',kickoff=F['kickoff_time'],home='Ev',away='Dep',sample=[6,7],
                   latest=['2026-12-01']*2,simulation=dict(trials=10000,outcomes=[4000,3000,3000],over25=5000,btts=1400))
        f=dict(F,calendar_model=None)
        self.assertEqual(v.ranking(f,model)[0],dict(market='BTTS',index=0,percent=86))
        self.assertEqual(v.ranking(f,dict(model,sample=[4,6])),[])

    def test_isolation(self):
        s=Store()
        key='v107/reports/1234567890000.json.gz'
        v.create(s,key,{'ok':True})
        self.assertRaises(AssertionError,v.create,s,key,{})
        self.assertRaises(ValueError,v.create,s,'v10/daily/a',{})
        s.docs[key]['Body']=b'broken'
        self.assertRaises(ValueError,v.read,s,key)

    def test_telegram(self):
        pick=dict(id=ID,league='en.2',home='Ev',away='Dep',source='observed',market='BTTS',
                  index=0,odds=3.2,kickoff=int((NOW+timedelta(hours=1)).timestamp()*1000),model=dict(probability=.6))
        slip=dict(day=F['date'],locked=NOW.isoformat(),picks=[pick])
        self.assertEqual(v.coupon(slip)[0]['primary']['index'],0)
        self.assertRaises(ValueError,v.coupon,dict(slip,picks=[dict(pick,source='manual')]))
        # A priced market may never ride on model-implied odds.
        self.assertRaises(ValueError,v.coupon,dict(slip,picks=[dict(pick,source='model')]))

    def test_telegram_technical(self):
        # V110 technical coupon: source="model", technical market, index 0/1.
        # 1.55^3 = 3.72 lands inside the 3-4 window.
        base=dict(id=ID,league='fr.2',home='Ev',away='Dep',source='model',market='KORNERS_8_5',
                  index=1,odds=1.55,kickoff=int((NOW+timedelta(hours=1)).timestamp()*1000),
                  model=dict(probability=.645))
        picks=[dict(base,id=f"11111111-1111-1111-1111-11111111111{i}") for i in (1,2,3)]
        slip=dict(day=F['date'],locked=NOW.isoformat(),
                  coupons=[dict(theme='korner',title='t',picks=picks)])
        rows=v.coupon(slip)
        self.assertEqual(len(rows),3)
        self.assertEqual(rows[0]['primary']['market'],'KORNERS_8_5')
        self.assertEqual(rows[0]['theme'],'korner')
        # Technical legs demand source="model"; "observed" is rejected.
        self.assertRaises(ValueError,v.coupon,dict(slip,coupons=[
            dict(theme='korner',picks=[dict(p,source='observed') for p in picks])]))
        # A technical market under a legacy flat slip is still validated.
        self.assertRaises(ValueError,v.coupon,
                          dict(day=F['date'],locked=NOW.isoformat(),picks=[dict(base,source='observed')]))

    def test_technical_settle(self):
        # V110 technical settlement reads corners/cards/half-corners from the final.
        kick=NOW-timedelta(hours=5)
        end=NOW+timedelta(hours=1)
        base=dict(id=ID,league='fr.2',home='Ev',away='Dep',day='2026-12-19',
                  kickoff=kick.isoformat(),locked=(NOW-timedelta(hours=6)).isoformat(),
                  primary=dict(market='KORNERS_8_5',index=1,percent=64))
        fin=dict(id=ID,league='fr.2',home='Ev',away='Dep',
                 kickoff=kick.astimezone(timezone.utc).isoformat(),
                 score=[1,2],source='BZZOIRO_FINAL',corners=[3,9],yellow=[2,3],red=[0,1],half_corners=[1,4])
        r=v.result(base,fin,end)
        self.assertTrue(r['won']); self.assertEqual(r['technical'],'KORNERS_8_5'); self.assertEqual(r['total'],12)
        self.assertFalse(v.result(dict(base,primary=dict(market='KORNERS_8_5',index=0,percent=36)),fin,end)['won'])
        rc=v.result(dict(base,primary=dict(market='CARDS_3_5',index=1,percent=70)),fin,end)
        self.assertTrue(rc['won']); self.assertEqual(rc['total'],6)  # (2+3)+(0+1)
        rh=v.result(dict(base,primary=dict(market='HALF_CORNERS_3_5',index=1,percent=60)),fin,end)
        self.assertTrue(rh['won']); self.assertEqual(rh['total'],5)  # 1+4
        # Absent technical data stays pending - never guessed.
        no_c=dict(fin); del no_c['corners']
        self.assertIsNone(v.result(base,no_c,end))
        no_y=dict(fin); del no_y['yellow']
        self.assertIsNone(v.result(dict(base,primary=dict(market='CARDS_3_5',index=1,percent=70)),no_y,end))
        # Before kickoff+3h a leg never settles.
        self.assertIsNone(v.result(base,fin,NOW-timedelta(hours=4)))

    def test_two_runs(self):
        s=Store()
        with patch.object(v,'datetime',wraps=datetime) as clock, patch.object(v,'get') as read:
            clock.now.return_value=NOW
            read.side_effect=[{'matches':[F]},{'state':'READY','items':[]}]
            v.track(s)
            clock.now.return_value=NOW+timedelta(hours=6)
            read.side_effect=[dict(id=ID,league='en.2',home='Ev',away='Dep',kickoff=F['kickoff_time'],
                                   score=[0,0],source='BZZOIRO_FINAL'),{'matches':[]},{'state':'READY','items':[]}]
            v.track(s)
        self.assertEqual(len(s.docs),2)
        self.assertEqual(v.read(s,min(s.docs))['summary']['1']['overall']['incorrect'],1)


if __name__=='__main__':
    unittest.main()
