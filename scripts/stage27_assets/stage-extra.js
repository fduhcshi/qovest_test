(function () {
  'use strict';
  const data = window.STAGE_EXTRA;
  const rows = window.PAGE_DATA.rows;
  const palette = {
    violet: '#7563ae',
    blue: '#507cad',
    mist: '#dce4f5',
    gray: '#e8eaf2',
    rose: '#b35f78',
    ink: '#333351',
    grid: '#e9eaf3'
  };
  const observer = new ResizeObserver(entries => {
    for (const { target, contentRect } of entries) {
      if (contentRect.width) echarts.getInstanceByDom(target)?.resize();
    }
  });
  const tooltip = { trigger: 'axis', axisPointer: { type: 'shadow' }, confine: true, renderMode: 'richText' };
  const grid = { left: 34, top: 18, right: 24, bottom: 60 };
  const legend = { bottom: 0, itemWidth: 12, itemHeight: 8, textStyle: { fontSize: 11 } };
  const categories = labels => ({
    type: 'category',
    data: labels,
    axisTick: { show: false },
    axisLine: { lineStyle: { color: '#ced3e6' } },
    axisLabel: { color: palette.ink, fontSize: 11, interval: 0 }
  });
  const values = (options = {}) => ({
    type: 'value',
    minInterval: 1,
    axisLabel: { color: palette.ink, fontSize: 11 },
    splitLine: { lineStyle: { color: palette.grid } },
    ...options
  });
  const count = ({ value }) => value ? String(value) : '';

  function show(id, option) {
    const element = document.getElementById(id);
    if (!window.echarts) {
      element.textContent = '图表未能加载。可展开原表或查看数据附录。';
      return;
    }
    function render() {
      const instance = echarts.init(element);
      instance.setOption({
        animation: false,
        textStyle: { color: palette.ink },
        tooltip,
        ...option
      });
      observer.observe(element);
    }
    const details = element.closest('details');
    if (details && !details.open) {
      details.addEventListener('toggle', function onOpen() {
        if (!details.open) return;
        details.removeEventListener('toggle', onOpen);
        render();
      });
    } else {
      render();
    }
  }

  function bars(labels, series, left, max) {
    return {
      grid: { left, top: 8, right: 24, bottom: series.length > 1 ? 54 : 28 },
      yAxis: { ...categories(labels), inverse: true },
      xAxis: values({ max }),
      legend: series.length > 1 ? legend : undefined,
      series: series.map(({ name, data: points, color, light }) => ({
        name,
        type: 'bar',
        stack: 'count',
        data: points,
        barMaxWidth: 24,
        itemStyle: { color },
        label: { show: true, position: 'inside', color: light ? palette.ink : '#fff', formatter: count }
      }))
    };
  }

  const families = ['report', 'backtest', 'monitor', 'futures'];
  const familyCount = mode => families.map(f => rows.filter(r => r.family === f && r.data_mode === mode).length);
  show('sample-chart', bars(
    ['研报', '量化回测', '市场监控', '期货分析'],
    [
      { name: '固定材料题', color: palette.violet, data: familyCount('controlled') },
      { name: '开放业务题', color: palette.mist, light: true, data: familyCount('live') }
    ],
    68, 10
  ));

  const audits = [data.original, data.calibrated, data.audited];
  show('calibration-chart', {
    grid,
    legend,
    xAxis: categories(['原规则', '单位校准', '歧义另列']),
    yAxis: values(),
    series: [
      ['correct', '数值匹配', palette.violet, '#fff'],
      ['incorrect', '不匹配', palette.rose, '#fff'],
      ['unknown', '未知', palette.gray, palette.ink],
      ['excluded_protocol_ambiguity', '歧义另列', palette.mist, palette.ink]
    ].map(([key, name, color, labelColor]) => ({
      name, type: 'bar', stack: 'targets', barMaxWidth: 62,
      data: audits.map(g => g[key] || 0),
      itemStyle: { color },
      label: { show: key !== 'incorrect', color: labelColor, formatter: count }
    }))
  });

  const modeNames = { light: '轻量', standard: '标准', deep: '深度' };
  show('mode-audit-chart', {
    color: [palette.mist, palette.violet],
    grid: { ...grid, top: 30 },
    legend,
    xAxis: categories(data.modes.map(row => modeNames[row.mode])),
    yAxis: values({ max: Math.max(...data.modes.map(row => row.targets)) }),
    series: [['original_correct', '旧规则'], ['calibrated_correct', '单位校准后']].map(([key, name]) => ({
      name, type: 'bar', barMaxWidth: 28, data: data.modes.map(row => row[key]),
      label: { show: true, position: 'top' }
    }))
  });

  const { backtest } = data;
  const comparisons = ['参考程序', '生成代码'];
  const positions = [backtest.oracle_positions, backtest.observed_positions];
  show('positions-chart', {
    grid: { left: 64, top: 8, right: 6, bottom: 26 },
    tooltip: {
      ...tooltip,
      trigger: 'item',
      formatter: ({ value: [x, y, holding] }) =>
        '第 ' + (x + 1) + ' 段 · ' + comparisons[y] + ' · ' + (holding ? '持仓' : '空仓')
    },
    xAxis: { ...categories(positions[0].map((_, i) => String(i + 1))), splitArea: { show: true } },
    yAxis: { ...categories(comparisons), inverse: true },
    series: [{
      type: 'heatmap',
      data: positions.flatMap((series, y) => series.map((holding, x) => ({
        value: [x, y, holding],
        itemStyle: { color: holding ? [palette.violet, palette.blue][y] : palette.gray, borderColor: '#fff', borderWidth: 2 },
        label: { color: holding ? '#fff' : palette.ink }
      }))),
      label: { show: true, fontSize: 11, formatter: ({ value }) => value[2] ? '持仓' : '—' }
    }]
  });
  show('returns-chart', {
    color: [palette.violet, palette.blue],
    grid: { ...grid, left: 40, top: 26, bottom: 52 },
    tooltip: { ...tooltip, valueFormatter: v => Number(v).toFixed(5) + '%' },
    legend,
    xAxis: categories(['毛收益', '净收益']),
    yAxis: values({ axisLabel: { formatter: '{value}%' } }),
    series: ['oracle', 'observed'].map((key, i) => ({
      name: comparisons[i], type: 'bar', barMaxWidth: 34,
      data: ['gross', 'net'].map(metric => 100 * backtest[key + '_' + metric]),
      label: { show: true, position: 'top', formatter: ({ value }) => value.toFixed(2) + '%' }
    }))
  });

  const conditions = [
    ['same_conversation', '同一对话续写'],
    ['fresh_full_history', '新对话＋完整历史'],
    ['structured_state', '附结构化账本'],
    ['new_conversation_same_workspace', '同空间新对话'],
    ['latest_only', '仅最新材料']
  ];
  const results = conditions.map(([id]) => data.memory.find(row => row.condition === id));
  show('context-chart', bars(
    conditions.map(([, name]) => name),
    [
      { name: '匹配', color: palette.violet, data: results.map(row => row.correct) },
      { name: '不匹配', color: palette.rose, data: results.map(row => row.incorrect) },
      { name: '未知', color: palette.gray, light: true, data: results.map(row => row.unknown) }
    ],
    104, Math.max(...results.map(row => row.audited_targets))
  ));

  const fileStates = [
    ['retrieved', '已取回', palette.violet],
    ['partial', '部分取得', palette.blue],
    ['missing', '缺少完整交付', palette.rose],
    ['not_required', '无需文件', palette.gray]
  ];
  show('delivery-chart', {
    ...bars(fileStates.map(([, name]) => name), [{
      name: '案例数', color: palette.violet, data: fileStates.map(([id]) => data.delivery[id])
    }], 88),
    series: [{
      name: '案例数', type: 'bar', barMaxWidth: 24,
      data: fileStates.map(([id, , color]) => ({ value: data.delivery[id], itemStyle: { color } })),
      label: { show: true, position: 'right', color: palette.ink, formatter: count }
    }]
  });

  const appendix = document.getElementById('evidence-appendix');
  appendix.addEventListener('toggle', () => {
    if (appendix.open) {
      requestAnimationFrame(() => appendix.querySelectorAll('[role="img"]').forEach(el => {
        echarts.getInstanceByDom(el)?.resize();
      }));
    }
  });
  appendix.open = false;
})();
