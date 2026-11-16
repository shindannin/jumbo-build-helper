// Offline DOM smoke test; validates filtering/events without a browser dependency.
'use strict';
const fs = require('fs');
const vm = require('vm');
const assert = require('assert/strict');
const path = require('path');
const html = fs.readFileSync(path.join(__dirname, '../reports/cases.html'), 'utf8');
const scripts = [...html.matchAll(/<script\b([^>]*)>([\s\S]*?)<\/script>/g)];
assert.equal(scripts.length, 2);
const data = JSON.parse(scripts[0][2]);
const decode = value => value.replace(/&quot;/g, '"').replace(/&#x27;/g, "'").replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&amp;/g, '&');
class Element {
  constructor() {this.children=[];this.listeners={};this.dataset={};this.className='';this.value='';this.textContent='';this.hidden=false;this.open=false;}
  append(...nodes) {this.children.push(...nodes);}
  replaceChildren(...nodes) {this.children=[...nodes];}
  setAttribute(name,value) {this[name]=value;}
  addEventListener(event,callback) {(this.listeners[event] ||= []).push(callback);}
  dispatch(event) {(this.listeners[event] || []).forEach(callback=>callback());}
  get classList() {
    const element=this;
    const values=()=>element.className.split(/\s+/).filter(Boolean);
    return {
      remove(value) {element.className=values().filter(v=>v!==value).join(' ');},
      add(value) {element.className=[...new Set([...values(),value])].join(' ');},
      toggle(value,enabled) {if(enabled)this.add(value);else this.remove(value);},
    };
  }
}
const ids = Object.fromEntries([...html.matchAll(/\bid="([^"]+)"/g)].map(m=>[m[1],new Element()]));
ids['report-data'].textContent=scripts[0][2];
ids.compiler.value=Object.keys(data.versions)[0];
for(const name of ['outcome','actual','direction']) ids[name].value='all';
const cards=[...html.matchAll(/<article class="case"[^>]*data-search="([^"]*)">([\s\S]*?)<\/article>/g)].map(match=>{
  const card=new Element();card.dataset.search=decode(match[1]);
  const badges=['prediction','actual','outcome'].map(name=>{const el=new Element();el.className='badge '+name;el.dataset.label=name;return el;});
  const panels=Object.keys(data.versions).map(name=>{const el=new Element();el.dataset.version=name;return el;});
  const detail=new Element();
  card.querySelector=selector=>selector==='details'?detail:badges.find(el=>el.className.split(' ').includes(selector.slice(1))) || null;
  card.querySelectorAll=selector=>{assert.equal(selector,'[data-version]');return panels;};
  return card;
});
assert.equal(cards.length,268);
const document={
  getElementById(id) {assert.ok(ids[id], 'missing element '+id);return ids[id];},
  createElement() {return new Element();},
  querySelectorAll(selector) {
    if(selector==='.case')return cards;
    assert.equal(selector,'#commands [data-version]');
    return ids.commands.children.filter(el=>el.dataset.version);
  },
};
const context=vm.createContext({document});
vm.runInContext(scripts[1][2],context);
const shown=()=>cards.filter(card=>!card.hidden).length;
const event=(id,value,type='change')=>{ids[id].value=value;ids[id].dispatch(type);};
assert.equal(shown(),268);
assert.deepEqual(ids.stats.children.map(el=>el.children[0].textContent),[268,225,0,43]);
ids['unknown-only'].dispatch('click');assert.equal(shown(),43);
event('actual','fail');assert.equal(shown(),20);
event('actual','pass');assert.equal(shown(),23);
event('compiler','Clang 14');assert.equal(shown(),23);
ids.reset.dispatch('click');assert.equal(shown(),268);
event('outcome','wrong');assert.equal(shown(),0);assert.equal(ids.empty.hidden,false);
ids.reset.dispatch('click');event('search','macro_keyword_leak','input');assert.equal(shown(),2);
ids.expand.dispatch('click');assert.equal(cards.filter(card=>card.querySelector('details').open).length,2);
ids.collapse.dispatch('click');assert.equal(cards.filter(card=>card.querySelector('details').open).length,0);
ids.reset.dispatch('click');
// The success/unknown cell clears other filters and selects the corresponding subset.
ids.matrix.children[0].children[3].children[0].dispatch('click');assert.equal(shown(),23);
ids.reset.dispatch('click');event('direction','reverse');assert.equal(shown(),134);
console.log('Report DOM smoke: statistics, compiler switch, filters, search, matrix, expand/collapse OK');
