import type { Fixture } from './paper-coupon'

export type DailyOdds<T> = {
  matches:T[]
  odds_refresh?:'IDLE'|'LOADING'|'PAUSED'|'DISABLED'
  odds_status?:string
  league_coverage?:{league_id:string;status:string}[]
}

// Keep the partial bulletin usable as the shared server cache fills. Poll only
// the display projection, never a provider endpoint from the browser.
export function watchFixtureOdds<T extends Fixture>(
  day:string, receive:(data:DailyOdds<T>)=>void, failed:()=>void,
) {
  let active=true
  let timer:number|undefined
  let count=0
  let controller:AbortController|undefined
  async function refresh(){
    if(!active)return
    if(document.hidden){ timer=window.setTimeout(refresh,15000);return }
    controller=new AbortController()
    const timeout=window.setTimeout(()=>controller?.abort(),15000)
    let delay=300000
    try{
      const res=await fetch('/api/v1/fixtures/daily?day='+day+'&odds=true',{cache:'no-store',signal:controller.signal})
      if(!res.ok)throw Error('ODDS_UNAVAILABLE')
      const body:DailyOdds<T>=await res.json()
      if(!Array.isArray(body.matches))throw Error('INVALID_FIXTURES')
      if(!active)return
      if(body.odds_refresh==='LOADING'){
        delay=count++<24?5000:30000
      }else count=0
      receive(body)
    }catch{
      if(active)failed()
      delay=65000
    }finally{
      window.clearTimeout(timeout)
      if(active)timer=window.setTimeout(refresh,delay)
    }
  }
  void refresh()
  return ()=>{active=false;controller?.abort();window.clearTimeout(timer)}
}
