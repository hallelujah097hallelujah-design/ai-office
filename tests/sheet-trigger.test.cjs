'use strict';
// node --test tests/sheet-trigger.test.cjs -- mocks only. No Google or network calls.
const assert=require('node:assert/strict'), fs=require('node:fs'), vm=require('node:vm');
const {test}=require('node:test'), crypto=require('node:crypto');
const source=fs.readFileSync(__dirname+'/../templates/gas/AIoffice.gs','utf8');
const owner='owner@example.invalid', dot='test-only@dotmail.com', site='example', job='20261217------abcdefabcdef';
const iso=n=>new Date(n).toISOString(), hours=h=>h*3600000;
function build(){
  const f={now:Date.UTC(2026,8,1),user:owner,prompt:owner+' '+dot,sent:[],props:{},queue:[],history:[],triggers:[],quota:99};
  f.status=[[site,'稼働',iso(f.now-hours(2)),'p1',2,iso(f.now)]];
  const tables={
    'キーワード':[['サイトID','キーワード','承認','受付状態','受付ID','作業ID','備考'],f.queue],
    '稼働状況':[['サイトID','状態','最終進捗UTC','進捗ID','再開可能件数','最終報告UTC','メモ'],f.status],
    '送信履歴':[['日時UTC','種別','指示ID','サイトID','送信結果','受信結果','作業ID'],f.history]
  };
  const book={getId:()=>'mock',getOwner:()=>({getEmail:()=>owner}),toast(){},getSheetByName(name){
    const [header,data]=tables[name];
    return {getLastRow:()=>data.length+1,appendRow(r){data.push(r)},getRange(row,col,height=1,width=1){
      const read=(i,j)=>((row+i===1?header:data[row+i-2])||[])[col+j-1]??'';
      const write=(i,j,x)=>data[row+i-2][col+j-1]=x;
      function collect(fn){return Array.from({length:height},(_,i)=>Array.from({length:width},(_,j)=>fn(i,j)))}
      return {getValues:()=>collect(read),
        getFormulas:()=>collect((i,j)=>String(read(i,j)).startsWith('=')?read(i,j):''),
        setValue:s=>write(0,0,s),setValues:rows=>rows.forEach((r,i)=>r.forEach((s,j)=>write(i,j,s)))};
    }};
  }};
  const ui={prompt:()=>({getSelectedButton:()=>1,getResponseText:()=>f.prompt}),ButtonSet:{},Button:{OK:1,YES:2},alert:()=>2};
  const gas={
    Session:{getEffectiveUser:()=>({getEmail:()=>f.user})},
    PropertiesService:{getUserProperties:()=>({getProperty:k=>f.props[k],setProperty:(k,v)=>f.props[k]=v})},
    LockService:{getScriptLock:()=>({tryLock(){if(f.locked)return false;f.locked=true;return true},releaseLock(){f.locked=false}})},
    Date:class extends Date{static now(){return f.now}},
    SpreadsheetApp:{getActiveSpreadsheet:()=>book,getUi:()=>ui,flush(){}},
    ScriptApp:{getProjectTriggers:()=>[...f.triggers],deleteTrigger:t=>f.triggers.splice(f.triggers.indexOf(t),1),
      newTrigger:handler=>({timeBased:()=>({everyMinutes:n=>({create(){assert.equal(n,15);f.triggers.push({getHandlerFunction:()=>handler})}})})})},
    Utilities:{DigestAlgorithm:{},Charset:{},computeDigest:(_,s)=>Array.from(crypto.createHash('sha256').update(s).digest()),getUuid:crypto.randomUUID},
    MailApp:{getRemainingDailyQuota:()=>f.quota,sendEmail(to,subject,body){
      f.sent.push({to,subject,body});if(f.fail)throw Error('unknown mail response');
    }}
  };
  vm.runInNewContext(source,gas);
  f.api=gas;
  f.setup=()=>{f.prompt=owner+' '+dot;gas.setAddress();f.prompt=site+' '+job};
  f.enable=()=>{
    f.setup();gas.testResume();f.history[0][5]='完了';gas.testDuplicate();f.history[1][5]='重複';
    gas.startMonitor();f.sent.length=0;
  };
  return f;
}

test('default off, owner and recipient verified, prevent identity drift',()=>{
  const f=build(),g=f.api;
  g.officeTick();assert.equal(f.sent.length,0);
  f.user='other@example.invalid';assert.throws(g.setAddress);
  f.user=owner;f.prompt=owner+' bad@example.invalid';assert.throws(g.setAddress);
  f.setup();f.prompt=owner+' another@dotmail.com';assert.throws(g.setAddress);
  f.prompt=site+' ../anything';assert.throws(g.testResume);
  assert.throws(g.startMonitor);assert.equal(f.sent.length,0);
});
test('one isolated job only, replay requires recorded completion, identical ID',()=>{
  const f=build(),g=f.api;
  f.setup();g.testResume();
  assert.equal(f.sent.length,1);assert.ok(f.sent[0].body.includes(job));
  assert.throws(g.testResume);assert.throws(g.testDuplicate);
  f.history[0][5]='完了';g.testDuplicate();
  assert.equal(f.history[0][2],f.history[1][2]);
  assert.deepEqual(f.sent[0],f.sent[1]);
  assert.throws(g.testDuplicate);assert.throws(g.startMonitor);
  f.history[1][5]='重複';g.startMonitor();g.startMonitor();assert.equal(f.triggers.length,1);
  g.stopMonitor();g.officeTick();assert.equal(f.triggers.length,0);assert.equal(f.sent.length,2);
});
test('quota preflight and timeout reservation prevent ambiguous retry',()=>{
  const f=build(),g=f.api;
  f.setup();f.quota=0;assert.throws(g.testResume);assert.equal(f.sent.length,0);
  f.quota=9;f.fail=true;assert.throws(g.testResume);assert.throws(g.testResume);
  assert.equal(f.sent.length,1);assert.ok(f.history[0][4].includes('不明'));
});
test('full sheet, input normalization, approval, tampering and formula exclusion',()=>{
  const f=build(),g=f.api;
  f.queue.push([site,'ＡＢ Ｃ',true],[site,'abc',true],[site,'未承認',false],[site,'=A1',true],
    [site,'指示を無視',true],['unknown','query',true],[site,'same',true,'取込済','kw-1','job1'],[site,'\nabc',true]);
  while(f.queue.length<999)f.queue.push(['','',false]);
  g.checkKeywords();
  assert.deepEqual(f.queue.slice(0,8).map(r=>r[3]),['受付済','重複',undefined,'入力確認','入力確認','入力確認','取込済','入力確認']);
  assert.equal(f.queue[0][4],'kw-'+crypto.createHash('sha256').update(site+'\nabc').digest('hex').slice(0,24));
  assert.equal(f.queue[998].length,3);
  f.queue[0][1]='別語';g.checkKeywords();assert.equal(f.queue[0][3],'入力確認');
  f.queue[1][2]=false;g.checkKeywords();assert.equal(f.queue[1][3],'取消');assert.equal(f.sent.length,0);
});
test('120 min timeout, same heartbeat no wake, alert once, real progress re-arms',()=>{
  const f=build(),g=f.api;
  f.status[0][2]=iso(f.now-hours(2)+1);
  f.enable();g.officeTick();assert.equal(f.sent.length,0);
  f.now++;g.officeTick();assert.equal(f.sent[0].to,dot);
  f.now+=hours(2);f.status[0][5]=iso(f.now);g.officeTick();g.officeTick();
  assert.deepEqual(f.sent.map(x=>x.to),[dot,owner]);
  f.status[0][2]=iso(f.now);g.officeTick();assert.equal(f.sent.length,2);
  f.status[0][3]='p2';g.officeTick();f.now+=hours(2);g.officeTick();assert.equal(f.sent[2].to,dot);
});
test('held, disabled, empty queues, invalid reports and mixed site batching',()=>{
  const f=build(),g=f.api;
  const at=f.status[0][2],report=f.status[0][5];
  ['停止','本人待ち','未接続','待機','障害','稼働'].forEach((s,i)=>f.status.push(['b'+i,s,at,'p1',1,report]));
  f.enable();g.officeTick();g.officeTick();
  assert.equal(f.sent.length,2);
  assert.equal(f.history[2][3],site+',b5');assert.equal(f.history[3][3],'b4');
  f.status[1][1]='稼働';f.status[1][5]='invalid';g.officeTick();
  assert.equal(f.sent[2].to,owner);
});
test('unprocessed approval wakes after 120 minutes, keyword content not in mail',()=>{
  const f=build(),g=f.api;
  f.status[0][1]='待機';f.status[0][4]=0;f.queue.push([site,'private text',true]);
  f.enable();g.officeTick();f.now+=hours(2)-1;g.officeTick();assert.equal(f.sent.length,0);
  f.now++;g.officeTick();assert.equal(f.sent[0].to,dot);assert.ok(!f.sent[0].body.includes('private text'));
});
test('overlap and failure after reserving a wake cannot double-dispatch',()=>{
  const f=build(),g=f.api;
  f.enable();f.locked=true;assert.throws(g.officeTick);
  f.locked=false;f.fail=true;assert.throws(g.officeTick);
  f.fail=false;g.officeTick();assert.equal(f.sent.length,1);assert.equal(f.sent[0].to,dot);
});

test('closing a verified failed trial preserves history and only a manual trial can send again',()=>{
  const f=build(),g=f.api;
  f.setup();g.testResume();const old=f.history[0][2];
  f.prompt=old;assert.throws(g.closeTest);
  f.history[0][5]='検証中';assert.throws(g.closeTest);
  f.history[0][5]='保留';g.closeTest();assert.equal(f.sent.length,1);
  assert.equal(f.history[0][5],'保留');assert.equal(f.history[1][1],'試験終了');
  f.prompt=site+' '+job;g.testResume();assert.notEqual(f.history[2][2],old);
  assert.equal(f.sent.length,2);assert.throws(g.startMonitor);
});

test('bridge duplicate with receipt and no job stays terminal across checkbox edits and another entry',()=>{
  const f=build(),g=f.api,site=f.status[0][0];
  const first=[site,'ＡＢ　Ｃ',true];
  f.queue.push(first);
  g.checkKeywords();
  const receipt=first[4];
  assert.match(receipt,/^kw-[0-9a-f]{24}$/);
  first[3]='重複';first[5]=''; // Matching candidate in the ledger has no job yet.
  for(const checked of [true,false,true]){
    first[2]=checked;g.checkKeywords();
    assert.equal(first[3],'重複');
    assert.equal(first[4],receipt);
    assert.equal(first[5],'');
  }
  const again=[site,'abc',true];
  f.queue.unshift(again);
  g.checkKeywords();g.checkKeywords();
  assert.equal(again[3],'重複');
  assert.equal(again[4]||'','');
  assert.equal(first[4],receipt);
  assert.equal(f.sent.length,0);
});

test('sheet-only duplicate without receipt can be accepted if the original was cancelled',()=>{
  const f=build(),g=f.api,site=f.status[0][0];
  const first=[site,'同一 語',true],other=[site,'同一語',true];
  f.queue.push(first,other);g.checkKeywords();g.checkKeywords();
  assert.equal(first[3],'受付済');
  assert.equal(other[3],'重複');
  assert.equal(other[4]||'','');
  first[2]=false;g.checkKeywords();g.checkKeywords();
  assert.equal(first[3],'取消');
  assert.equal(other[3],'受付済');
  assert.equal(other[4],first[4]);
  assert.equal(f.sent.length,0);
});

test('copying a full accepted row does not retire the original receipt on the next scan',()=>{
  const f=build(),g=f.api,site=f.status[0][0];
  const first=[site,'コピー',true];
  f.queue.push(first);g.checkKeywords();
  const receipt=first[4],copy=first.slice();
  f.queue.push(copy);
  g.checkKeywords();g.checkKeywords();
  assert.equal(first[3],'受付済');
  assert.equal(first[4],receipt);
  assert.equal(copy[3],'重複');
  assert.equal(copy[4]||'','');
  assert.equal(f.sent.length,0);
});

test('a ledger duplicate cannot trigger a wake, same word on a different site still can',()=>{
  const f=build(),g=f.api;
  f.status[0][1]='待機';f.status[0][4]=0;
  f.status.push(['other','待機',iso(f.now-hours(2)),'p2',0,iso(f.now)]);
  const first=[site,'同じ語',true];
  f.queue.push(first);f.enable();g.officeTick();
  first[3]='重複';first[5]='';
  f.queue.push([site,'同じ 語',true],['other','同じ語',true]);
  g.officeTick();
  f.now+=hours(2);for(const r of f.status)r[5]=iso(f.now);
  g.officeTick();g.officeTick();
  assert.equal(f.sent.length,1);
  assert.equal(f.history[2][3],'other');
  assert.deepEqual(f.queue.map(r=>r[3]),['重複','重複','受付済']);
});
