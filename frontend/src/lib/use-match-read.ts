"use client";
import { useCallback, useEffect, useState } from "react";
import { isMatchReadPayload } from "@/lib/matches";
export function useMatchRead<T>(endpoint: string) {
 const [data,setData] = useState<T | null>(null), [error,setError] = useState<"request"|"timeout"|"not-found"|null>(null), [version,setVersion] = useState(0);
 const [loadedEndpoint,setLoadedEndpoint] = useState("");
 const refresh = useCallback(() => setVersion(value=>value+1),[]);
 useEffect(()=>{
  const controller = new AbortController();
  const timer = setTimeout(()=>controller.abort("timeout"),12000);
  let active = true;
  setData(null); setError(null);
  fetch(`/api/v1/${endpoint}`,{signal:controller.signal,cache:"no-store"})
   .then(async response=>{if(!response.ok)throw new Error(response.status===404?"MATCH_NOT_FOUND":"MATCH_READ_FAILED");return response.json();})
   .then(value=>{if(!isMatchReadPayload(value,endpoint.startsWith("match-center?")))throw new Error("INVALID_MATCH_RESPONSE");if(active){setLoadedEndpoint(endpoint);setData(value as T);}})
   .catch(reason=>{if(active)setError(controller.signal.reason==="timeout"?"timeout":reason.message==="MATCH_NOT_FOUND"?"not-found":"request");}).finally(()=>clearTimeout(timer));
  return ()=>{active=false;clearTimeout(timer);controller.abort();};
 },[endpoint,version]);
 return {data:loadedEndpoint===endpoint?data:null,error,refresh};
}
