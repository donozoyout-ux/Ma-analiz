import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { test } from "node:test";
import ts from "typescript";
async function load(name) {
  const source = await readFile(new URL("../src/lib/"+name+".ts", import.meta.url), "utf8");
  const js = ts.transpileModule(source,{compilerOptions:{module:ts.ModuleKind.ESNext}}).outputText;
  return import("data:text/javascript;base64,"+Buffer.from(js).toString("base64"));
}
const {v6ReadOnlyRelease}=await load("v6-release");
const {acceptsV6Summary}=await load("v6-contract");
test("production interface requires both release gates",()=>{
  const keys=["NODE_ENV","V6_READ_ONLY_ENABLED","MA_ANALIZ_WEB_READ_ONLY"];
  const prior=keys.map(k=>process.env[k]);
  try {
    process.env.NODE_ENV="production";
    process.env.V6_READ_ONLY_ENABLED="1";
    process.env.MA_ANALIZ_WEB_READ_ONLY="true";
    assert.equal(v6ReadOnlyRelease(),true);
    delete process.env.MA_ANALIZ_WEB_READ_ONLY;
    assert.equal(v6ReadOnlyRelease(),false);
    process.env.MA_ANALIZ_WEB_READ_ONLY="true";
    delete process.env.V6_READ_ONLY_ENABLED;
    assert.equal(v6ReadOnlyRelease(),false);
    process.env.V6_READ_ONLY_ENABLED="1";
    process.env.NODE_ENV="development";
    assert.equal(v6ReadOnlyRelease(),false);
  } finally {
    keys.forEach((k,i)=>prior[i]===undefined?delete process.env[k]:process.env[k]=prior[i]);
  }
});
test("bulletin-ready is accepted without archive verification, never publishable",()=>{
  assert.equal(acceptsV6Summary({status:"V6_BULLETIN_READY",publishable:false},false),true);
  assert.equal(acceptsV6Summary({status:"VERIFIED_R2_READ_ONLY",publishable:false},false),true);
  assert.equal(acceptsV6Summary({status:"V6_BULLETIN_READY",publishable:true},false),false);
  assert.equal(acceptsV6Summary({status:"V6_BULLETIN_READY"},false),false);
  assert.equal(acceptsV6Summary({status:"UNKNOWN",publishable:false},false),false);
  assert.equal(acceptsV6Summary({status:"V6_BULLETIN_READY",publishable:false},true),false);
  assert.equal(acceptsV6Summary(null,false),false);
});
test("local contract stays isolated and nonpublishable",()=>{
  assert.equal(acceptsV6Summary({status:"ISOLATED_SOURCE_REPORTED_PREVIEW",production:"NO_GO",publishable:false},true),true);
  assert.equal(acceptsV6Summary({status:"ISOLATED_SOURCE_REPORTED_PREVIEW",production:"GO",publishable:false},true),false);
  assert.equal(acceptsV6Summary({status:"ISOLATED_SOURCE_REPORTED_PREVIEW",production:"NO_GO",publishable:false},false),false);
});
