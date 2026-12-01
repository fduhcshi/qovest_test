(function(){
  'use strict';
  const data=window.PAGE_DATA, all=data.rows, $=id=>document.getElementById(id);
  const familyNames={report:'研报',backtest:'回测',monitor:'监控',futures:'期货'};
  const statusNames={execution_completed:'执行结束',retrieved:'文件已取回',not_required:'本题无需文件',partial:'文件部分取得',missing:'完整文件未取回',rule_calibrated_semantics_pending:'结构化已核查，语义待复核'};
  $('provenance').textContent=data.metadata.trace_source==='fixture'?'离线合成验证 · 此处所有成绩来自自建测试夹具，用于验收评测工具，不代表 Qovest 的质量、速度或工具能力。':'实际运行记录 · 只展示已采集证据；数值目标之外的金融质量仍待独立复核。';
  if(data.metadata.summary_note)$('provenance').textContent=data.metadata.summary_note;
  $('updated').textContent='数据更新：'+(data.metadata.updated_at||'未知')+' · 来源：'+data.metadata.trace_source+' · 批次状态：'+(data.metadata.status||'未知');
  [['family','family'],['mode','mode'],['state','status']].forEach(([id,key])=>[...new Set(all.map(r=>r[key]))].sort().forEach(v=>{const o=document.createElement('option');o.value=v;o.textContent=familyNames[v]||statusNames[v]||v;$(id).appendChild(o);}));
  document.querySelectorAll('#method article h2').forEach(h=>{const link=document.createElement('a');link.href='#'+h.id;link.textContent=h.textContent;link.className='subnav';document.querySelector('aside nav').appendChild(link);});
  let selected=[],timer=null;
  const chart=window.echarts?echarts.init($('chart')):null;
  const quality=window.echarts?echarts.init($('quality-chart')):null;
  const memory=window.echarts?echarts.init($('memory-chart')):null;
  const theme=getComputedStyle(document.body);
  const themeColor=(name,fallback)=>theme.getPropertyValue(name).trim()||fallback;
  const primary=themeColor('--chart-primary','#21645f');
  const secondary=themeColor('--chart-secondary','#acc3b2');
  const n=(v,d=3)=>v===null||v===undefined?'N/A':Number(v).toFixed(d);
  function cell(tr,primary,secondary){const td=document.createElement('td');td.textContent=primary;if(secondary){const small=document.createElement('small');small.textContent=secondary;td.appendChild(small);}tr.appendChild(td);}
  function update(){
    selected=all.filter(r=>($('family').value==='all'||r.family===$('family').value)&&($('mode').value==='all'||r.mode===$('mode').value)&&($('state').value==='all'||r.status===$('state').value));
    const known=selected.reduce((a,r)=>a+r.numeric_known,0),expected=selected.reduce((a,r)=>a+r.numeric_expected,0),correct=selected.reduce((a,r)=>a+r.numeric_correct,0);
    const stats=[['运行样本',selected.length,'筛选后的运行数'],['执行完成',selected.filter(r=>r.status==='execution_completed').length,'只表示执行终态'],[data.metadata.numeric_scope_label?'已判定槽位匹配率':'已判定数值正确率',known?(correct/known*100).toFixed(1)+'%':'N/A',correct+'正确 / '+known+'已判定'],['数值可评价覆盖',expected?(known/expected*100).toFixed(1)+'%':'N/A',known+'已判定 / '+expected+'预定义目标']];
    $('stats').replaceChildren();stats.forEach(([label,value,sub])=>{const div=document.createElement('div');div.className='stat';[['span',label],['b',value],['small',sub]].forEach(([tag,t])=>{const x=document.createElement(tag);x.textContent=t;div.appendChild(x);});$('stats').appendChild(div);});
    $('rows').replaceChildren();selected.forEach(r=>{const tr=document.createElement('tr');cell(tr,r.title,r.run_ref+' · 尝试'+(r.attempt||1)+' · '+r.steps_completed+'/'+r.steps_expected+'轮');cell(tr,(familyNames[r.family]||r.family)+' / '+r.mode,'确认：'+(r.confirmed_mode||'未知'));cell(tr,statusNames[r.status]||r.status,statusNames[r.artifact_status]||r.artifact_status);cell(tr,n(r.numeric_accuracy),r.numeric_known+'/'+r.numeric_expected+'已判定'+((data.metadata.supplements||{})[r.run_ref]?'；文档附录'+data.metadata.supplements[r.run_ref].correct+'/'+data.metadata.supplements[r.run_ref].n_expected+'匹配':''));cell(tr,r.all_turn_numeric_errors,r.review_pending+'项待复核');cell(tr,r.tool_calls+'次 / '+n(r.duration_seconds,2)+'秒',r.collection_messages+'轮文件采集');$('rows').appendChild(tr);});$('empty').hidden=!!selected.length;
    if(chart){const modes=['light','standard','deep'];chart.setOption({animation:false,color:[secondary,primary],tooltip:{trigger:'axis',axisPointer:{type:'shadow'}},legend:{bottom:0},grid:{left:40,right:10,top:24,bottom:55},xAxis:{type:'category',data:modes},yAxis:{type:'value',minInterval:1,name:'运行数'},series:[{name:'全部运行',type:'bar',barMaxWidth:42,data:modes.map(m=>selected.filter(r=>r.mode===m).length)},{name:'执行完成',type:'bar',barMaxWidth:42,data:modes.map(m=>selected.filter(r=>r.mode===m&&r.status==='execution_completed').length)}]},true);}else $('chart').textContent='图表库未加载；完整数据仍可在表格和CSV查看。';
  }
  const originalUpdate=update;
  update=function(){originalUpdate();
    if(quality){const families=Object.keys(familyNames);const totals=families.map(f=>selected.filter(r=>r.family===f).reduce((a,r)=>({known:a.known+r.numeric_known,expected:a.expected+r.numeric_expected,correct:a.correct+r.numeric_correct}),{known:0,expected:0,correct:0}));
      quality.setOption({animation:false,color:[primary,secondary],title:{text:data.metadata.numeric_scope_label||'最终目标：正确率与可评价覆盖',textStyle:{fontSize:14}},tooltip:{trigger:'axis'},legend:{bottom:0},grid:{top:55,bottom:55,left:50,right:20},xAxis:{type:'category',data:families.map(f=>familyNames[f])},yAxis:{type:'value',min:0,max:1},series:[{name:'正确 / 已判定',type:'bar',data:totals.map(t=>t.known?t.correct/t.known:null)},{name:'已判定 / 要求',type:'bar',data:totals.map(t=>t.expected?t.known/t.expected:null)}]},true);}
    if(memory){const refs=new Set(selected.map(r=>r.run_ref));const observations=(data.metadata.longitudinal||[]).filter(r=>refs.has(r.run_ref));const names=[...new Set(observations.map(r=>r.condition))];
      memory.setOption({animation:false,color:[primary],title:{text:observations.length?'持续研究：受影响目标的更新覆盖':'持续研究：当前筛选无已采集状态义务',textStyle:{fontSize:14}},tooltip:{trigger:'axis'},grid:{top:55,bottom:100,left:50,right:20},xAxis:{type:'category',data:names.map(n=>({same_conversation:'同会话',new_conversation_same_workspace:'同空间新会话',fresh_full_history:'全历史重放',latest_only:'仅最新材料',structured_state:'事实账本'}[n]||n)),axisLabel:{rotate:15,fontSize:10}},yAxis:{type:'value',min:0,max:1},series:[{name:'正确更新 / 应更新',type:'bar',data:names.map(n=>{const rows=observations.filter(r=>r.condition===n);const total=rows.reduce((s,r)=>s+r.changed_expected,0);return total?rows.reduce((s,r)=>s+r.updated_correct,0)/total:null;})}]},true);}
  };
  ['family','mode','state'].forEach(id=>$(id).addEventListener('change',update));
  $('reset').onclick=()=>{['family','mode','state'].forEach(id=>$(id).value='all');update();};
  function download(content,name,type){const a=document.createElement('a'),u=URL.createObjectURL(new Blob([content],{type}));a.href=u;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(u),1000);}
  $('csv').onclick=()=>{const keys=Object.keys(all[0]||{run_ref:'',case_id:'',status:''});const quote=v=>{let s=v===null||v===undefined?'':String(v);if(/^[=+@-]/.test(s))s="'"+s;return '"'+s.replace(/"/g,'""')+'"';};download('\ufeff'+[keys.map(quote).join(','),...selected.map(r=>keys.map(k=>quote(r[k])).join(','))].join('\r\n'),'filtered-results.csv','text/csv;charset=utf-8');};
  $('png').onclick=()=>{if(!chart)return;const a=document.createElement('a');a.href=chart.getDataURL({type:'png',pixelRatio:2,backgroundColor:themeColor('--paper','#fcfcf8')});a.download='mode-comparison.png';a.click();};
  $('auto-refresh').onchange=()=>{if(timer)clearInterval(timer);timer=$('auto-refresh').checked?setInterval(()=>location.reload(),30000):null;};
  window.addEventListener('resize',()=>{[chart,quality,memory].forEach(c=>c&&c.resize());});update();
})();
