(function(){
      const d=window.STAGE_EXTRA;
      const c=echarts.init(document.getElementById('calibration-chart'));
      const groups=[d.original,d.calibrated,d.audited];
      c.setOption({animation:false,color:['#8681c7','#bc7185','#a4aec7','#83aadf'],tooltip:{trigger:'axis'},legend:{bottom:0},grid:{top:25,left:45,right:15,bottom:65},xAxis:{type:'category',data:['原规则','单位等价校准','歧义对称排除']},yAxis:{type:'value',name:'目标数'},series:[['correct','数值匹配'],['incorrect','不匹配'],['unknown','未知'],['excluded_protocol_ambiguity','题面歧义排除']].map(([key,name])=>({name,type:'bar',stack:'targets',data:groups.map(g=>g[key]||0)}))});
      const m=echarts.init(document.getElementById('mode-audit-chart'));
      m.setOption({animation:false,color:['#83aadf','#8681c7'],tooltip:{trigger:'axis'},legend:{bottom:0},grid:{top:25,left:45,right:15,bottom:65},xAxis:{type:'category',data:d.modes.map(r=>r.mode)},yAxis:{type:'value',name:'匹配目标 / 4',min:0,max:4,minInterval:1},series:[{name:'旧规则',type:'bar',data:d.modes.map(r=>r.original_correct)},{name:'单位校准后',type:'bar',data:d.modes.map(r=>r.calibrated_correct)}]});
      const appendix=document.getElementById('evidence-appendix');
      appendix.addEventListener('toggle',()=>{
        if(!appendix.open)return;
        requestAnimationFrame(()=>document.querySelectorAll(
          '#chart,#quality-chart,#memory-chart,#calibration-chart,#mode-audit-chart'
        ).forEach(el=>echarts.getInstanceByDom(el)?.resize()));
      });
      appendix.open=false;
      window.addEventListener('resize',()=>{if(appendix.open){c.resize();m.resize();}});
    })();