"""Generate a self-contained Golden-Ratio Mini Program UI/UX interactive preview from open-geo v7 results."""

from __future__ import annotations

import argparse
import json
from pathlib import Path


HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Trail-True-Graph · Open-Geo v7 三条实测轨迹黄金分割 UI/UX 预览</title>
  <script src="https://www.gstatic.com/antigravity/web/dev/tailwindcss.min.js"></script>
  <style>
    /* 严格 3 档黄金分割字号：12px / 19px / 31px (1 : 1.618 : 2.618) */
    .t-sm { font-size: 12px; }
    .t-md { font-size: 19px; }
    .t-lg { font-size: 31px; }

    .mp-shell {
      width: 100%;
      max-width: 393px;
      border-radius: 30px;
      overflow: hidden;
      background: #f3f5f1;
      color: #1d2924;
      box-shadow: 0 24px 60px rgba(0, 0, 0, 0.16);
      border: 1px solid #dfe5e1;
      position: relative;
    }
    .mp-nav {
      background: #f3f5f1;
      height: 46px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 0 16px;
      border-bottom: 1px solid #e6ebe7;
      position: sticky;
      top: 0;
      z-index: 20;
    }
    .mp-capsule {
      display: inline-flex;
      align-items: center;
      border: 1px solid rgba(29, 41, 36, 0.14);
      border-radius: 999px;
      background: rgba(255, 255, 255, 0.72);
      height: 28px;
      padding: 0 10px;
      font-size: 12px;
      color: #1d2924;
      gap: 8px;
      cursor: pointer;
    }
    .mp-scroll {
      height: 720px;
      overflow-y: auto;
      -webkit-overflow-scrolling: touch;
      background: #f3f5f1;
    }
    .no-scrollbar::-webkit-scrollbar { display: none; }
    .no-scrollbar { -ms-overflow-style: none; scrollbar-width: none; }
    .minimap-window {
      position: absolute;
      top: -6px;
      height: 60px;
      border: 2px solid #28483d;
      border-radius: 8px;
      background: rgba(40, 72, 61, 0.1);
      box-shadow: 0 3px 10px rgba(29, 41, 36, 0.18);
      pointer-events: none;
      z-index: 2;
      box-sizing: border-box;
    }
    .minimap-window::before,
    .minimap-window::after {
      content: '';
      position: absolute;
      top: 50%;
      width: 2px;
      height: 16px;
      border-radius: 999px;
      background: rgba(40, 72, 61, 0.55);
      transform: translateY(-50%);
    }
    .minimap-window::before { left: 4px; }
    .minimap-window::after { right: 4px; }
    .badge-safe { color: #4d7d66; background: rgba(77, 125, 102, 0.11); }
    .badge-caution { color: #826227; background: rgba(181, 139, 60, 0.12); }
    .badge-uncertain { color: #bc6c4d; background: rgba(188, 108, 77, 0.12); }
    .badge-critical { color: #a64b42; background: rgba(166, 75, 66, 0.11); }
    .badge-unknown { color: #6d726e; background: #edf1ed; }
    .evidence-pill {
      display: inline-flex;
      align-items: center;
      flex-shrink: 0;
      height: 21px;
      margin-right: 8px;
      padding: 0 8px;
      border-radius: 6px;
      background: #edf1ed;
    }
    .pill-direct { background: rgba(77, 125, 102, 0.11); color: #4d7d66; }
    .pill-partial { background: rgba(181, 139, 60, 0.12); color: #826227; }
    .pill-indirect { background: #edf1ed; color: #52615a; }
    .pill-negative { background: rgba(166, 75, 66, 0.11); color: #a64b42; }
    .evidence-dot {
      width: 6px;
      height: 6px;
      flex: 0 0 6px;
      margin-right: 5px;
      border-radius: 50%;
    }
    .evidence-tag-text {
      font-size: 12px;
      font-weight: 600;
      line-height: 1;
      white-space: nowrap;
    }
    .mp-tabbar {
      height: 54px;
      background: #ffffff;
      border-top: 1px solid #dfe5e1;
      display: flex;
      align-items: center;
      justify-content: space-around;
    }
    .mp-tabbar.hidden-bar { display: none; }
    .mp-tab-item {
      display: flex;
      flex-direction: column;
      align-items: center;
      justify-content: center;
      font-size: 11px;
      font-weight: 500;
      color: #7f8b85;
      line-height: 1.2;
      cursor: pointer;
    }
    .mp-tab-item.active {
      color: #28483d;
      font-weight: 600;
    }
    .mp-scroll.has-tabbar {
      height: 666px;
    }
    .upload-page {
      min-height: 100%;
      display: flex;
      flex-direction: column;
      justify-content: flex-end;
      padding: 21px;
      background: #f3f5f1;
      box-sizing: border-box;
    }
    .hero-block {
      position: relative;
      margin-bottom: 21px;
    }
    .hero-mark {
      width: 82px;
      height: 82px;
      position: absolute;
      top: -8px;
      right: -4px;
      opacity: 0.08;
      transform: rotate(-6deg);
      pointer-events: none;
    }
    .history-card {
      width: 204px;
      margin-right: 13px;
      padding: 13px;
      border: 1px solid #dfe5e1;
      border-radius: 16px;
      background: #ffffff;
      box-shadow: 0 1px 6px rgba(0, 0, 0, 0.06);
      flex-shrink: 0;
      box-sizing: border-box;
      text-align: left;
      cursor: pointer;
      transition: opacity 0.15s ease;
    }
    .history-card:last-child { margin-right: 0; }
    .history-card:active { opacity: 0.85; }
    .endpoint-flag {
      position: absolute;
      width: 24px;
      height: 24px;
      border-radius: 50%;
      background: #ffffff;
      border: 1.5px solid #dfe5e1;
      box-shadow: 0 2px 6px rgba(29, 41, 36, 0.18);
      transform: translate(-50%, -50%);
      z-index: 10;
      pointer-events: none;
      box-sizing: border-box;
      display: flex;
      align-items: center;
      justify-content: center;
      font-size: 12px;
      line-height: 1;
    }

    @keyframes modalFadeIn {
      from { opacity: 0; }
      to { opacity: 1; }
    }
    @keyframes modalDialogPop {
      from { opacity: 0; transform: scale(0.94); }
      to { opacity: 1; transform: scale(1); }
    }
    @keyframes modalSpin {
      from { transform: rotate(0deg); }
      to { transform: rotate(360deg); }
    }
    .modal-overlay {
      position: absolute;
      inset: 0;
      z-index: 50;
      display: none;
      align-items: center;
      justify-content: center;
      padding: 21px;
      box-sizing: border-box;
    }
    .modal-overlay.open { display: flex; }
    .modal-scrim {
      position: absolute;
      inset: 0;
      background: rgba(29, 41, 36, 0.42);
      animation: modalFadeIn 0.22s ease forwards;
    }
    .modal-dialog {
      position: relative;
      z-index: 2;
      width: 100%;
      padding: 21px;
      border: 1px solid #dfe5e1;
      border-radius: 20px;
      background: #ffffff;
      box-shadow: 0 16px 44px rgba(29, 41, 36, 0.24);
      box-sizing: border-box;
      animation: modalDialogPop 0.26s cubic-bezier(0.32, 0.72, 0, 1) forwards;
    }
    .modal-spinner {
      width: 16px;
      height: 16px;
      flex: 0 0 16px;
      border: 2px solid rgba(40, 72, 61, 0.16);
      border-top-color: #28483d;
      border-radius: 50%;
      box-sizing: border-box;
      animation: modalSpin 0.85s linear infinite;
    }

    .sheet-layer {
      position: absolute;
      inset: 0;
      z-index: 40;
      display: none;
    }
    .sheet-layer.open { display: block; }
    .sheet-panel {
      position: absolute;
      left: 0; right: 0; bottom: 0;
      height: 62%;
      background: #f3f5f1;
      border-radius: 16px 16px 0 0;
      box-shadow: 0 -13px 34px rgba(29, 41, 36, 0.18);
      display: flex;
      flex-direction: column;
      padding: 8px 20px 20px;
      transition: height 0.25s ease;
    }
    .sheet-panel.expanded { height: 88%; }
  </style>
</head>
<body class="bg-[var(--background)] text-[var(--foreground)] antialiased m-0 p-0">
  <div class="max-w-6xl mx-auto px-4 py-5 flex flex-col lg:flex-row items-start justify-center gap-6">
    <!-- Left panel: Track & Screen Switcher (Test Harness Outside Phone Shell) -->
    <div class="w-full lg:w-80 shrink-0 space-y-3 text-xs">
      <div class="bg-[var(--card)] border border-[var(--border)] rounded-xl p-4 space-y-3">
        <div>
          <div class="font-semibold text-sm text-[var(--foreground)]">页面与实测轨迹切换</div>
          <div class="text-[var(--muted-foreground)] mt-1 leading-relaxed">
            基于 Open-Geo v7 开源地信引擎实测生成，严格按最新黄金分割 UI/UX（首页 + 分析弹窗 + 报告页）渲染。
          </div>
        </div>
        <div id="screen-switcher" class="grid grid-cols-3 gap-1 p-1 rounded-lg bg-[var(--secondary)]"></div>
        <div id="track-selector" class="space-y-2"></div>
      </div>

      <div id="track-meta-card" class="bg-[var(--card)] border border-[var(--border)] rounded-xl p-4 space-y-2"></div>
    </div>

    <!-- Right panel: Golden-Ratio Mini Program Phone Shell -->
    <div class="w-full flex justify-center">
      <div class="mp-shell">
        <div class="mp-nav">
          <button id="nav-back-btn" type="button" class="t-md text-[#1d2924] w-12 text-left leading-none bg-transparent border-0 p-0 cursor-pointer" title="返回首页">‹</button>
          <span id="nav-title" class="t-sm font-semibold text-[#1d2924]">Trail Intelligence</span>
          <button id="open-sheet-btn" type="button" class="mp-capsule" title="查看轨迹溯源与公开参考">
            <span>•••</span><span class="opacity-30">|</span><span>◎</span>
          </button>
        </div>

        <div id="mp-body" class="mp-scroll no-scrollbar"></div>

        <div id="mp-tabbar" class="mp-tabbar">
          <button type="button" data-tab="eval" class="mp-tab-item active bg-transparent border-0">
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" style="margin-bottom: 2px;">
              <path d="M3 18 9 7l5 7 3-4 4 8H3Z"/>
            </svg>
            <span>评估</span>
          </button>
          <button type="button" data-tab="map" class="mp-tab-item bg-transparent border-0">
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" style="margin-bottom: 2px;">
              <polygon points="3 6 9 3 15 6 21 3 21 18 15 21 9 18 3 21"/>
              <line x1="9" y1="3" x2="9" y2="18"/>
              <line x1="15" y1="6" x2="15" y2="21"/>
            </svg>
            <span>实时地图</span>
          </button>
        </div>

        <div id="analyzing-modal" class="modal-overlay"></div>

        <div id="sheet-layer" class="sheet-layer">
          <div id="sheet-scrim" class="absolute inset-0 bg-[#1d2924]/25"></div>
          <div id="sheet-panel" class="sheet-panel">
            <button id="sheet-handle" type="button" class="w-full py-2 flex justify-center cursor-pointer" aria-label="展开或收起">
              <span class="w-9 h-1 rounded-full bg-[#dfe5e1]"></span>
            </button>
            <div class="flex items-center justify-between mb-2">
              <strong class="t-md font-semibold text-[#1d2924]">轨迹溯源与参考</strong>
              <button id="sheet-close" type="button" class="w-7 h-7 t-md leading-none text-[#7f8b85] cursor-pointer">×</button>
            </div>
            <div id="sheet-records" class="flex-1 overflow-y-auto no-scrollbar"></div>
          </div>
        </div>
      </div>
    </div>
  </div>

  <script>
    const BUNDLE = __BUNDLE_JSON__;

    const TONE_COLOR = { safe: '#4d7d66', caution: '#b58b3c', uncertain: '#bc6c4d', critical: '#a64b42', unknown: '#6d726e' };
    const TONE_BG = { safe: 'rgba(77,125,102,0.08)', caution: 'rgba(181,139,60,0.09)', uncertain: 'rgba(188,108,77,0.10)', critical: 'rgba(166,75,66,0.12)', unknown: 'rgba(109,114,110,0.08)' };
    const TONE_BG_ACTIVE = { safe: 'rgba(77,125,102,0.17)', caution: 'rgba(181,139,60,0.19)', uncertain: 'rgba(188,108,77,0.20)', critical: 'rgba(166,75,66,0.22)', unknown: 'rgba(109,114,110,0.16)' };
    const DOT_COLOR = { direct: '#4d7d66', partial: '#b58b3c', indirect: '#6d726e', negative: '#a64b42' };

    const ANALYSIS_STEPS = [
      { label: '解析路线与海拔', percent: 16 },
      { label: '计算坡度与累计升降', percent: 32 },
      { label: '按通行风险切段', percent: 56 },
      { label: '匹配路线证据', percent: 82 },
      { label: '生成风险结论', percent: 100 }
    ];

    const state = {
      screen: 'home',
      modalOpen: false,
      modalStep: 0,
      modalPercent: 16,
      trackIndex: 0,
      selectedId: null,
      savedScrollLeft: null
    };
    const HISTORY_DATES = ['06/10', '05/24', '05/12'];
    let cleanupDragListeners = null;
    let modalTimers = [];

    const mpBody = document.getElementById('mp-body');
    const mpTabbar = document.getElementById('mp-tabbar');
    const navBackBtn = document.getElementById('nav-back-btn');
    const screenSwitcherEl = document.getElementById('screen-switcher');
    const analyzingModalEl = document.getElementById('analyzing-modal');
    const sheetLayer = document.getElementById('sheet-layer');
    const sheetPanel = document.getElementById('sheet-panel');
    const sheetRecords = document.getElementById('sheet-records');
    const trackSelectorEl = document.getElementById('track-selector');
    const trackMetaEl = document.getElementById('track-meta-card');

    function currentBundleItem() {
      return BUNDLE.tracks[state.trackIndex] || BUNDLE.tracks[0];
    }

    function currentReport() {
      return currentBundleItem().miniapp_report;
    }

    function activeSegments() {
      return currentReport().viewAZones || [];
    }

    function pickDefaultSegmentId() {
      const segs = activeSegments();
      return segs[0]?.id || null;
    }

    function escapeHtml(str) {
      return String(str ?? '').replace(/[&<>"']/g, ch => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));
    }

    function getEvidenceCategory(item) {
      if (item && item.category) return item.category;
      const summary = String((item && item.summary) || '');
      if ((item && item.type === 'indirect') || /路网|附近|周边|山脊/.test(summary)) return '路网';
      if ((item && item.type === 'partial') || /路况|山口|塌方|积雪|三年|两年|旧轨迹/.test(summary)) return '路况';
      return '记录';
    }

    function clearModalTimers() {
      modalTimers.forEach(id => clearTimeout(id));
      modalTimers = [];
    }

    function renderAnalyzingModal() {
      if (!state.modalOpen) {
        analyzingModalEl.classList.remove('open');
        analyzingModalEl.innerHTML = '';
        return;
      }
      analyzingModalEl.classList.add('open');
      const stepsHtml = ANALYSIS_STEPS.map((step, idx) => {
        const isDone = idx < state.modalStep || (idx === state.modalStep && state.modalPercent >= 100);
        const isActive = idx === state.modalStep && state.modalPercent < 100;
        const slotHtml = isDone
          ? '<span class="t-sm font-bold text-[#4d7d66] leading-none">✓</span>'
          : isActive
            ? '<span class="modal-spinner"></span>'
            : `<span class="t-sm font-medium text-[#7f8b85] leading-none">${idx + 1}</span>`;
        const textColor = isDone
          ? 'color:#4d7d66;font-weight:500;'
          : isActive
            ? 'color:#1d2924;font-weight:500;'
            : 'color:#7f8b85;';
        const borderCls = idx < ANALYSIS_STEPS.length - 1 ? 'border-b border-[#edf1ee]' : '';
        const padTop = idx === 0 ? '0' : '13px';
        return `
          <div class="flex items-center ${borderCls}" style="padding: ${padTop} 0 13px;">
            <div class="shrink-0 flex items-center justify-center" style="width: 21px; height: 21px; margin-right: 13px;">
              ${slotHtml}
            </div>
            <div class="min-w-0 flex-1 t-sm truncate" style="line-height: 1.5; ${textColor}">${step.label}</div>
          </div>
        `;
      }).join('');

      analyzingModalEl.innerHTML = `
        <div class="modal-scrim"></div>
        <div class="modal-dialog">
          <div style="margin-bottom: 21px;">
            <div class="flex items-baseline justify-start">
              <span class="t-md font-semibold text-[#1d2924]" style="line-height: 1.3;">分析路线中...</span>
              <span class="t-md font-semibold text-[#28483d] shrink-0" style="margin-left: 8px; line-height: 1.3; font-variant-numeric: tabular-nums;">${state.modalPercent}%</span>
            </div>
          </div>
          <div class="border-b border-[#edf1ee]">
            ${stepsHtml}
          </div>
          <div style="padding-top: 13px;">
            <div class="t-sm text-[#7f8b85] text-left" style="line-height: 1.5;">* 数据不足时会明确标记“未知”，不会生成虚假轨迹证据。</div>
            <div class="t-sm text-[#7f8b85] text-left" style="margin-top: 8px; line-height: 1.5;">* 本报告不能替代当地向导、实时天气、封路公告和个人现场决策。</div>
          </div>
          <div style="margin-top: 21px; padding-top: 8px; text-align: center;">
            <button id="modal-cancel-btn" type="button" class="t-sm font-medium text-[#52615a] bg-transparent border-0 p-0 cursor-pointer active:opacity-60" style="line-height: 1.5;">取消分析</button>
          </div>
        </div>
      `;
      const cancelBtn = document.getElementById('modal-cancel-btn');
      if (cancelBtn) cancelBtn.addEventListener('click', cancelAnalyzingModal);
    }

    function cancelAnalyzingModal() {
      clearModalTimers();
      state.modalOpen = false;
      renderAnalyzingModal();
      renderSidebar();
    }

    function startAnalyzingModal(targetIdx, autoFinish = true) {
      clearModalTimers();
      state.screen = 'home';
      state.trackIndex = targetIdx;
      state.modalOpen = true;
      state.modalStep = 0;
      state.modalPercent = ANALYSIS_STEPS[0].percent;
      render(false);
      renderAnalyzingModal();
      renderSidebar();

      if (!autoFinish) {
        // Freeze smoothly at mid-progress (step 2 active, steps 0-1 completed in green) so reviewer can inspect modal states
        state.modalStep = 2;
        state.modalPercent = 56;
        renderAnalyzingModal();
        return;
      }

      const schedule = [
        { delay: 420, step: 1, pct: 32 },
        { delay: 860, step: 2, pct: 56 },
        { delay: 1340, step: 3, pct: 82 },
        { delay: 1840, step: 4, pct: 96 },
        { delay: 2240, step: 4, pct: 100 }
      ];
      schedule.forEach(item => {
        modalTimers.push(setTimeout(() => {
          if (!state.modalOpen) return;
          state.modalStep = item.step;
          state.modalPercent = item.pct;
          renderAnalyzingModal();
        }, item.delay));
      });
      modalTimers.push(setTimeout(() => {
        if (!state.modalOpen) return;
        state.modalOpen = false;
        renderAnalyzingModal();
        openTrackReport(targetIdx);
      }, 2680));
    }

    function openTrackReport(idx) {
      clearModalTimers();
      state.modalOpen = false;
      renderAnalyzingModal();
      state.trackIndex = idx;
      state.selectedId = pickDefaultSegmentId();
      state.savedScrollLeft = null;
      state.screen = 'report';
      render(false);
    }

    function renderSidebar() {
      const activeTab = state.modalOpen ? 'modal' : state.screen;
      screenSwitcherEl.innerHTML = [
        { id: 'home', label: '首页' },
        { id: 'modal', label: '分析弹窗' },
        { id: 'report', label: '报告页' }
      ].map(tab => {
        const active = activeTab === tab.id;
        const cls = active
          ? 'bg-[#28483d] text-white font-semibold shadow-sm'
          : 'text-[var(--muted-foreground)] hover:text-[var(--foreground)]';
        return `<button type="button" data-screen="${tab.id}" class="py-1.5 px-1.5 rounded-md text-center transition cursor-pointer ${cls}">${tab.label}</button>`;
      }).join('');

      screenSwitcherEl.querySelectorAll('[data-screen]').forEach(btn => {
        btn.addEventListener('click', () => {
          const target = btn.dataset.screen;
          if (target === 'modal') {
            startAnalyzingModal(state.trackIndex, false);
          } else {
            clearModalTimers();
            state.modalOpen = false;
            renderAnalyzingModal();
            state.screen = target;
            render(false);
          }
        });
      });

      trackSelectorEl.innerHTML = BUNDLE.tracks.map((item, idx) => {
        const rep = item.miniapp_report;
        const active = idx === state.trackIndex && state.screen === 'report';
        const borderCls = active ? 'border-[#28483d] bg-[var(--accent)]/40 ring-1 ring-[#28483d]' : 'border-[var(--border)] hover:bg-[var(--accent)]/20';
        return `
          <button type="button" data-track-idx="${idx}" class="w-full text-left rounded-lg border p-2.5 transition cursor-pointer ${borderCls}">
            <div class="flex items-center justify-between gap-2">
              <span class="font-semibold text-[var(--foreground)] truncate">${escapeHtml(rep.fileName.replace(/\.gpx$/i, ''))}</span>
              <span class="shrink-0 font-semibold" style="color:${TONE_COLOR[rep.overallTone]}">${escapeHtml(rep.overallLevel)}</span>
            </div>
            <div class="text-[var(--muted-foreground)] mt-1 truncate">${escapeHtml(rep.routeName)}</div>
            <div class="text-[var(--muted-foreground)] mt-1 flex flex-wrap gap-x-2 gap-y-0.5 font-mono">
              <span>${rep.distanceKm} km</span>
              <span>↑${rep.ascentM} m</span>
              <span>OSM ${rep.geoSummary.osmMatchPct}%</span>
              <span>L3 ${rep.geoSummary.traceCoveragePct}%</span>
            </div>
          </button>
        `;
      }).join('');

      trackSelectorEl.querySelectorAll('[data-track-idx]').forEach(btn => {
        btn.addEventListener('click', () => openTrackReport(Number(btn.dataset.trackIdx)));
      });

      const item = currentBundleItem();
      const rep = item.miniapp_report;
      const gs = rep.geoSummary;
      const base = item.baseline_scores;
      const cand = item.scores;
      trackMetaEl.innerHTML = `
        <div class="font-semibold text-[var(--foreground)]">引擎核验数据（仅测试面板展示）</div>
        <div class="grid grid-cols-2 gap-2 pt-1">
          <div class="rounded-lg border border-[var(--border)] p-2">
            <div class="text-[var(--muted-foreground)]">主通险 (v7)</div>
            <div class="font-mono font-bold text-sm mt-0.5" style="color:${TONE_COLOR[rep.overallTone]}">${cand.primary_hazard_risk} ${cand.primary_hazard_badge}</div>
            <div class="text-[var(--muted-foreground)] mt-0.5">Baseline: ${base.primary_hazard_risk}</div>
          </div>
          <div class="rounded-lg border border-[var(--border)] p-2">
            <div class="text-[var(--muted-foreground)]">体能参考</div>
            <div class="font-mono font-bold text-sm mt-0.5 text-[var(--foreground)]">${cand.physical_reference_score} ${cand.physical_reference_badge}</div>
            <div class="text-[var(--muted-foreground)] mt-0.5">独立单列</div>
          </div>
        </div>
        <div class="space-y-1 text-[var(--muted-foreground)] pt-1 leading-relaxed">
          <div>• <strong>路况 × 地形</strong>：${cand.trail_risk} × ${cand.terrain_risk}（耦合极危 ${cand.coupled_danger_segments} 段）</div>
          <div>• <strong>OSM 路网</strong>：${gs.osmMatchPct}% 贴合 · 最远公路 ${gs.maxBailoutKm ?? '>3'} km${gs.osmSparse ? '（底图稀疏）' : ''}</div>
          <div>• <strong>L3 真人 GPS</strong>：总重合 ${gs.traceCoveragePct}% · 近3年 ${gs.recent3yTraceCount} 条 (${gs.recent3yCoveragePct}%)${gs.latestVerifiedYear ? ` · 最新 ${gs.latestVerifiedYear}` : ''}</div>
          <div>• <strong>DEM 核验</strong>：MAE ${gs.demMaeM ?? '—'} m · ±60m 最大侧坡 ${gs.demCrossMaxPct ?? '—'}%</div>
          <div>• <strong>Integrity 校验</strong>：<span class="font-mono text-[#4d7d66] font-semibold">${item.integrity.status}</span>（${item.elapsed_s}s）</div>
        </div>
        <button id="sidebar-sheet-btn" type="button" class="w-full mt-1 py-2 px-3 rounded-lg border border-[var(--border)] bg-[var(--secondary)] text-[var(--secondary-foreground)] font-medium cursor-pointer hover:opacity-90">
          查看轨迹溯源 & 公开参考 (${rep.webEvidenceItems.length})
        </button>
      `;
      document.getElementById('sidebar-sheet-btn').addEventListener('click', openSheet);
    }

    function renderSheetContent() {
      const rep = currentReport();
      const flagsHtml = (rep.provenanceFlags || []).map(f => `
        <div class="flex items-start py-2 border-b border-[#dfe5e1]">
          <span class="shrink-0 w-2 h-2 mt-1.5 mr-2 rounded-full bg-[#28483d]"></span>
          <div class="t-sm text-[#1d2924] leading-relaxed">${escapeHtml(f)}</div>
        </div>
      `).join('');

      const webHtml = (rep.webEvidenceItems || []).map(it => `
        <div class="py-2.5 border-b border-[#dfe5e1]">
          <div class="t-sm font-semibold text-[#1d2924] leading-snug">${escapeHtml(it.title)}</div>
          <div class="t-sm text-[#7f8b85] mt-0.5">${escapeHtml(it.date || '—')} · ${escapeHtml(it.anchor || '区域')}</div>
          <div class="t-sm text-[#52615a] mt-1 leading-relaxed">${escapeHtml(it.fact)}</div>
        </div>
      `).join('') || '<div class="t-sm text-[#7f8b85] py-2">暂无公开文字参考</div>';

      sheetRecords.innerHTML = `
        <div class="t-sm font-semibold text-[#52615a] mt-1 mb-1">轨迹文件核验</div>
        ${flagsHtml}
        <div class="t-sm font-semibold text-[#52615a] mt-3 mb-1">公开路况参考</div>
        ${webHtml}
      `;
    }

    function openSheet() {
      renderSheetContent();
      sheetLayer.classList.add('open');
    }
    function closeSheet() {
      sheetLayer.classList.remove('open');
      sheetPanel.classList.remove('expanded');
    }

    navBackBtn.addEventListener('click', () => {
      if (state.screen !== 'home') {
        state.screen = 'home';
        render(false);
      }
    });
    document.getElementById('open-sheet-btn').addEventListener('click', openSheet);
    document.getElementById('sheet-scrim').addEventListener('click', closeSheet);
    document.getElementById('sheet-close').addEventListener('click', closeSheet);
    document.getElementById('sheet-handle').addEventListener('click', () => sheetPanel.classList.toggle('expanded'));

    function renderUploadHome() {
      navBackBtn.style.visibility = 'hidden';
      navBackBtn.style.pointerEvents = 'none';
      mpTabbar.classList.remove('hidden-bar');
      mpBody.classList.add('has-tabbar');

      const cardsHtml = BUNDLE.tracks.map((item, idx) => {
        const rep = item.miniapp_report;
        const dateStr = HISTORY_DATES[idx] || '06/01';
        return `
          <button type="button" data-history-idx="${idx}" class="history-card">
            <div class="t-sm text-[#7f8b85]" style="line-height: 1.4;">${dateStr}</div>
            <div class="t-sm font-semibold text-[#1d2924] truncate" style="margin-top: 8px; line-height: 1.4;">${escapeHtml(rep.routeName)}</div>
            <div class="t-sm text-[#7f8b85]" style="margin-top: 8px; line-height: 1.4;">${rep.distanceKm} km · 爬升 ${rep.ascentM.toLocaleString()} m</div>
            <div style="margin-top: 13px;">
              <span class="inline-flex items-center t-sm font-semibold badge-${rep.overallTone}" style="height: 21px; padding: 0 8px; border-radius: 6px; line-height: 1;">
                ${escapeHtml(rep.overallLevel)}
              </span>
            </div>
          </button>
        `;
      }).join('');

      mpBody.innerHTML = `
        <div class="upload-page">
          <div class="hero-block">
            <svg class="hero-mark" viewBox="0 0 100 100" aria-hidden="true">
              <path d="M7 82 31 34l16 26 16-39 30 61" fill="none" stroke="#28483d" stroke-width="4"/>
              <path d="M16 82h67" fill="none" stroke="#28483d" stroke-width="3"/>
            </svg>
            <div class="t-lg font-bold text-[#1d2924]" style="line-height: 1.24;">你的轨迹<br>到底有没有坑</div>
            <div class="t-sm text-[#7f8b85]" style="margin-top: 8px; line-height: 1.6;">
              上山前先帮你查一遍：哪里真有路、哪里容易走断、哪段最费腿。
            </div>
          </div>

          <div class="bg-white border border-[#dfe5e1] rounded-2xl shadow-sm" style="padding: 21px;">
            <div class="flex items-center justify-between">
              <div class="t-md font-bold text-[#1d2924]" style="line-height: 1.3;">上传路线开始分析</div>
              <span class="inline-flex items-center t-sm font-medium text-[#52615a] bg-[#edf1ed] shrink-0" style="height: 21px; margin-left: 8px; padding: 0 8px; border-radius: 6px; line-height: 1;">GPX / KML</span>
            </div>

            <div style="margin-top: 13px;">
              <button type="button" data-upload-demo="wechat" class="w-full flex items-center justify-between text-left border-0 cursor-pointer transition active:opacity-90" style="padding: 13px; border-radius: 12px; background: #28483d;">
                <div class="min-w-0 flex-1" style="margin-right: 13px;">
                  <div class="t-sm font-semibold text-white" style="line-height: 1.4;">从微信上传</div>
                  <div class="t-sm" style="margin-top: 8px; line-height: 1.4; color: rgba(255,255,255,0.78);">从微信聊天记录选取轨迹文件</div>
                </div>
                <span class="t-md font-semibold text-white shrink-0 leading-none">›</span>
              </button>

              <button type="button" data-upload-demo="file" class="w-full flex items-center justify-between text-left cursor-pointer transition active:opacity-90" style="margin-top: 8px; padding: 13px; border-radius: 12px; border: 1px solid #dfe5e1; background: #f3f5f1;">
                <div class="min-w-0 flex-1" style="margin-right: 13px;">
                  <div class="t-sm font-semibold text-[#1d2924]" style="line-height: 1.4;">从文件上传</div>
                  <div class="t-sm text-[#7f8b85]" style="margin-top: 8px; line-height: 1.4;">从手机本地文件选取轨迹文件</div>
                </div>
                <span class="t-md font-semibold text-[#28483d] shrink-0 leading-none">›</span>
              </button>
            </div>
          </div>

          <div style="margin-top: 21px;">
            <div class="flex items-center justify-between" style="margin-bottom: 13px;">
              <div class="t-md font-semibold text-[#1d2924]" style="line-height: 1.3;">历史查询</div>
              <button type="button" id="home-view-all-btn" class="t-sm font-semibold text-[#28483d] bg-transparent border-0 p-0 cursor-pointer" style="line-height: 1.4;">查看全部</button>
            </div>

            <div class="overflow-x-auto no-scrollbar" style="width: calc(100% + 21px); margin-right: -21px;">
              <div class="inline-flex" style="padding-right: 21px; padding-bottom: 8px;">
                ${cardsHtml}
              </div>
            </div>
          </div>
        </div>
      `;

      mpBody.querySelectorAll('[data-history-idx]').forEach(btn => {
        btn.addEventListener('click', () => openTrackReport(Number(btn.dataset.historyIdx)));
      });
      mpBody.querySelectorAll('[data-upload-demo]').forEach(btn => {
        btn.addEventListener('click', () => startAnalyzingModal(state.trackIndex, true));
      });
      const viewAllBtn = document.getElementById('home-view-all-btn');
      if (viewAllBtn) {
        viewAllBtn.addEventListener('click', () => openTrackReport(state.trackIndex));
      }
      renderSidebar();
      mpBody.scrollTop = 0;
    }

    function render(preserveScroll = false) {
      if (cleanupDragListeners) {
        cleanupDragListeners();
        cleanupDragListeners = null;
      }
      if (state.screen === 'home') {
        renderUploadHome();
        return;
      }
      navBackBtn.style.visibility = 'visible';
      navBackBtn.style.pointerEvents = 'auto';
      mpTabbar.classList.add('hidden-bar');
      mpBody.classList.remove('has-tabbar');

      const prevTop = preserveScroll ? mpBody.scrollTop : 0;
      const report = currentReport();
      const segments = activeSegments();
      if (!state.selectedId || !segments.some(s => s.id === state.selectedId)) {
        state.selectedId = pickDefaultSegmentId();
      }
      const sel = segments.find(s => s.id === state.selectedId) || segments[0];
      const TRACK_W = Math.max(760, Math.min(1320, Math.round(report.distanceKm * 24 + 40)));

      const maxSlopeText = sel.maxSlopePercent != null ? `${sel.maxSlopePercent}%` : '未知';

      mpBody.innerHTML = `
        <div style="padding: 13px 21px 21px;">
          <div style="margin-bottom: 21px;">
            <div class="t-md font-semibold text-[#1d2924] leading-snug">${escapeHtml(report.routeName)}</div>
            <div class="t-sm text-[#7f8b85]" style="margin-top: 8px;">
              ${report.distanceKm} km · 累计爬升 ${report.ascentM.toLocaleString()} m
            </div>
          </div>

          <div style="margin-bottom: 21px;">
            <div class="t-lg font-bold leading-tight" style="color: ${TONE_COLOR[report.overallTone]};">${escapeHtml(report.overallLevel)}</div>
            <div class="t-sm font-medium text-[#1d2924] leading-relaxed" style="margin-top: 8px;">${escapeHtml(report.conclusion)}</div>
          </div>

          <!-- Scrollable Profile with 8px page margin (split by risk zones) + Minimap -->
          <div style="margin-left: -13px; margin-right: -13px;">
            <div id="epw-viewport" class="w-full border-t border-[#dfe5e1] bg-transparent overflow-x-auto no-scrollbar cursor-grab select-none">
              <div class="relative" style="width: ${TRACK_W}px;">
                <div class="relative bg-[#fbfcfa] border-b border-[#dfe5e1]" style="width: ${TRACK_W}px; height: 156px; box-sizing: content-box;">
                  <canvas id="epw-main" style="width: ${TRACK_W}px; height: 156px; display: block;"></canvas>
                  <div id="epw-hits"></div>
                </div>
                <span id="epw-start-dot" class="endpoint-flag" style="left: 20px; top: 146px;">🚩</span>
                <span id="epw-finish-dot" class="endpoint-flag" style="left: ${TRACK_W - 20}px; top: 112px;">🏁</span>
                <div id="epw-axis" class="relative h-[30px] bg-transparent"></div>
              </div>
            </div>

            <div id="epw-minimap" class="relative h-[48px] border border-[#dfe5e1] rounded-lg bg-[#edf1ed] cursor-pointer select-none" style="margin: 13px 13px 0;">
              <div class="absolute inset-0 rounded-lg overflow-hidden">
                <canvas id="epw-mini" style="width: 100%; height: 48px; display: block;"></canvas>
              </div>
              <div id="epw-window" class="minimap-window"></div>
            </div>
          </div>

          <!-- Bottom segment detail card (strict 8px / 13px / 21px spacing) -->
          <div class="bg-white border border-[#dfe5e1] rounded-2xl shadow-sm" style="margin-top: 21px; padding: 21px;">
            <div class="t-md font-semibold text-[#8c8c8c]">${escapeHtml(sel.label)}</div>
            <div style="margin: 13px 0;">
              <span class="inline-block rounded-lg t-md font-semibold leading-tight badge-${sel.road.tone}" style="padding: 8px 13px;">
                ${escapeHtml(sel.road.level)}
              </span>
            </div>
            <div class="t-sm font-medium text-[#1d2924] leading-relaxed tracking-[0.06em]" style="margin-top: 8px;">${escapeHtml(sel.conclusion)}</div>
            <div class="t-sm text-[#7f8b85]" style="margin-top: 8px;">最大坡度 ${maxSlopeText} · 爬升 ${sel.ascentM} m · 下降 ${sel.descentM} m</div>

            <div class="border-t border-[#edf1ee]" style="margin-top: 13px; padding-top: 8px;">
              ${sel.evidence.map((ev, idx) => `
                <div class="flex items-start ${idx < sel.evidence.length - 1 ? 'border-b border-[#edf1ee]' : ''}" style="padding: 8px 0 ${idx < sel.evidence.length - 1 ? '8px' : '0'};">
                  <span class="evidence-pill pill-${ev.type || 'indirect'}">
                    <span class="evidence-dot" style="background:${DOT_COLOR[ev.type] || '#6d726e'};"></span>
                    <span class="evidence-tag-text">${escapeHtml(getEvidenceCategory(ev))}</span>
                  </span>
                  <div class="min-w-0 flex-1">
                    <div class="t-sm text-[#1d2924]" style="line-height: 21px;">${escapeHtml(ev.summary)}</div>
                  </div>
                </div>
              `).join('')}
            </div>
          </div>

          <div class="text-left t-sm text-[#7f8b85]" style="padding: 21px 16px 0; line-height: 1.35;">
            <div>* 路网来自 OpenStreetMap，地形高程结合原轨迹与 Copernicus DEM 核验，历史通行记录来自 OpenStreetMap 公开轨迹库。</div>
            <div style="margin-top: 13px;">* 本报告不能替代当地向导、实时天气、封路公告和个人现场决策。</div>
          </div>
        </div>
      `;

      renderSidebar();
      initWorkbench(TRACK_W);
      mpBody.scrollTop = prevTop;
    }

    function initWorkbench(TRACK_W) {
      const PAD_X = 20, MAIN_H = 156, MINI_H = 48;
      const report = currentReport();
      const segments = activeSegments();
      const profilePoints = (report.profilePoints || []).map(p => Array.isArray(p) ? { distanceKm: p[0], elevationM: p[1] } : p);
      const totalKm = Math.max(0.1, report.distanceKm);
      const minE = Math.min(...profilePoints.map(p => p.elevationM));
      const maxE = Math.max(...profilePoints.map(p => p.elevationM));
      const spanE = Math.max(1, maxE - minE);
      const plotW = TRACK_W - PAD_X * 2;
      const dpr = Math.min(2, window.devicePixelRatio || 2);
      const toneAt = km => (segments.find(s => km >= s.startKm && km <= s.endKm) || segments[segments.length - 1]).road.tone;

      const mainCanvas = document.getElementById('epw-main');
      mainCanvas.width = TRACK_W * dpr; mainCanvas.height = MAIN_H * dpr;
      const ctx = mainCanvas.getContext('2d');
      ctx.scale(dpr, dpr);
      const padTop = 18, curveBottomPad = 10, plotH = MAIN_H - padTop - curveBottomPad;
      const xOf = km => PAD_X + (km / totalKm) * plotW;
      const yOf = e => padTop + (1 - (e - minE) / spanE) * plotH;
      const baseY = MAIN_H;

      segments.forEach((seg, idx) => {
        const x1 = Math.round(xOf(seg.startKm)), x2 = Math.round(xOf(seg.endKm));
        const fillLeft = idx === 0 ? 0 : x1;
        const fillRight = idx === segments.length - 1 ? TRACK_W : x2;
        const active = seg.id === state.selectedId;
        const prevActive = idx > 0 && segments[idx - 1].id === state.selectedId;
        ctx.fillStyle = active ? TONE_BG_ACTIVE[seg.road.tone] : TONE_BG[seg.road.tone];
        ctx.fillRect(fillLeft, 0, Math.max(1, fillRight - fillLeft), baseY);
        if (seg.startKm > 0 && !active && !prevActive) {
          ctx.save(); ctx.strokeStyle = 'rgba(29,41,36,0.14)'; ctx.lineWidth = 1; ctx.setLineDash([3, 3]);
          ctx.beginPath(); ctx.moveTo(x1 + 0.5, 0); ctx.lineTo(x1 + 0.5, baseY); ctx.stroke(); ctx.restore();
        }
      });

      const firstPt = profilePoints[0], lastPt = profilePoints[profilePoints.length - 1];
      const grad = ctx.createLinearGradient(0, padTop, 0, baseY);
      grad.addColorStop(0, 'rgba(40,72,61,0.16)'); grad.addColorStop(1, 'rgba(40,72,61,0.02)');
      ctx.beginPath();
      ctx.moveTo(0, yOf(firstPt.elevationM));
      profilePoints.forEach(p => ctx.lineTo(xOf(p.distanceKm), yOf(p.elevationM)));
      ctx.lineTo(TRACK_W, yOf(lastPt.elevationM));
      ctx.lineTo(TRACK_W, baseY);
      ctx.lineTo(0, baseY);
      ctx.closePath();
      ctx.fillStyle = grad; ctx.fill();

      ctx.lineWidth = 2.8; ctx.lineCap = 'round'; ctx.lineJoin = 'round';
      ctx.strokeStyle = TONE_COLOR[toneAt(0)];
      ctx.beginPath(); ctx.moveTo(0, yOf(firstPt.elevationM)); ctx.lineTo(xOf(firstPt.distanceKm), yOf(firstPt.elevationM)); ctx.stroke();
      for (let i = 1; i < profilePoints.length; i++) {
        ctx.strokeStyle = TONE_COLOR[toneAt((profilePoints[i - 1].distanceKm + profilePoints[i].distanceKm) / 2)];
        ctx.beginPath(); ctx.moveTo(xOf(profilePoints[i - 1].distanceKm), yOf(profilePoints[i - 1].elevationM)); ctx.lineTo(xOf(profilePoints[i].distanceKm), yOf(profilePoints[i].elevationM)); ctx.stroke();
      }
      ctx.strokeStyle = TONE_COLOR[toneAt(totalKm)];
      ctx.beginPath(); ctx.moveTo(xOf(lastPt.distanceKm), yOf(lastPt.elevationM)); ctx.lineTo(TRACK_W, yOf(lastPt.elevationM)); ctx.stroke();

      ctx.strokeStyle = 'rgba(29,41,36,0.18)'; ctx.lineWidth = 1;
      [0, ...segments.map(s => s.endKm)].forEach(km => {
        const tx = xOf(km);
        ctx.beginPath(); ctx.moveTo(tx, baseY - 5); ctx.lineTo(tx, baseY); ctx.stroke();
      });

      const startDot = document.getElementById('epw-start-dot');
      const finishDot = document.getElementById('epw-finish-dot');
      if (startDot) startDot.style.top = `${yOf(firstPt.elevationM).toFixed(2)}px`;
      if (finishDot) finishDot.style.top = `${yOf(lastPt.elevationM).toFixed(2)}px`;

      const vp = document.getElementById('epw-viewport');
      let vpDragMoved = false;

      const hitsEl = document.getElementById('epw-hits');
      hitsEl.innerHTML = segments.map((seg, idx) => {
        const rawL = Math.round(xOf(seg.startKm)), rawR = Math.round(xOf(seg.endKm));
        const l = idx === 0 ? 0 : rawL;
        const r = idx === segments.length - 1 ? TRACK_W : rawR;
        const w = Math.max(16, r - l);
        const active = seg.id === state.selectedId;
        const c = TONE_COLOR[seg.road.tone];
        return `<div data-hit="${seg.id}" class="absolute top-0 cursor-pointer rounded box-border" style="left:${l}px;width:${w}px;height:156px;border:2px solid ${active ? c : 'transparent'};"></div>`;
      }).join('');
      hitsEl.querySelectorAll('[data-hit]').forEach(el => {
        el.addEventListener('click', () => {
          if (vpDragMoved) { vpDragMoved = false; return; }
          state.savedScrollLeft = vp.scrollLeft;
          state.selectedId = el.dataset.hit;
          render(true);
        });
      });

      const rawTicks = [{ km: 0, l: PAD_X, text: '0 km' }, ...segments.map(s => ({ km: s.endKm, l: xOf(s.endKm), text: `${Number(s.endKm.toFixed(1))} km` }))];
      const ticks = rawTicks.filter((t, i) => {
        if (i === 0 || i === rawTicks.length - 1) return true;
        const next = rawTicks[rawTicks.length - 1];
        return (next.l - t.l) > 42;
      });
      document.getElementById('epw-axis').innerHTML = ticks.map((t, i) => {
        const tx = i === 0 ? 'font-weight:600;color:#52615a;' : i === ticks.length - 1 ? 'transform:translateX(-100%);font-weight:600;color:#52615a;' : 'transform:translateX(-50%);';
        return `<span class="absolute top-2 t-sm text-[#7f8b85] whitespace-nowrap" style="left:${t.l}px;${tx}">${t.text}</span>`;
      }).join('');

      const miniWrap = document.getElementById('epw-minimap');
      const miniCanvas = document.getElementById('epw-mini');
      const mw = miniWrap.clientWidth || 320;
      miniCanvas.width = mw * dpr; miniCanvas.height = MINI_H * dpr;
      const mctx = miniCanvas.getContext('2d');
      mctx.scale(dpr, dpr);
      const mPadTop = 7, mBottomPad = 2, mPlotW = Math.max(1, mw), mPlotH = Math.max(1, MINI_H - mPadTop - mBottomPad);
      const mx = km => (km / totalKm) * mPlotW;
      const my = e => mPadTop + (1 - (e - minE) / spanE) * mPlotH;
      const mGrad = mctx.createLinearGradient(0, mPadTop, 0, MINI_H);
      mGrad.addColorStop(0, 'rgba(40,72,61,0.16)');
      mGrad.addColorStop(1, 'rgba(40,72,61,0.04)');
      mctx.beginPath();
      profilePoints.forEach((p, i) => i === 0 ? mctx.moveTo(mx(p.distanceKm), my(p.elevationM)) : mctx.lineTo(mx(p.distanceKm), my(p.elevationM)));
      mctx.lineTo(mw, MINI_H); mctx.lineTo(0, MINI_H); mctx.closePath();
      mctx.fillStyle = mGrad; mctx.fill();
      mctx.lineWidth = 2.2; mctx.lineCap = 'round'; mctx.lineJoin = 'round';
      for (let i = 1; i < profilePoints.length; i++) {
        mctx.strokeStyle = TONE_COLOR[toneAt((profilePoints[i - 1].distanceKm + profilePoints[i].distanceKm) / 2)];
        mctx.beginPath(); mctx.moveTo(mx(profilePoints[i - 1].distanceKm), my(profilePoints[i - 1].elevationM)); mctx.lineTo(mx(profilePoints[i].distanceKm), my(profilePoints[i].elevationM)); mctx.stroke();
      }

      const winEl = document.getElementById('epw-window');
      function syncWindow() {
        const vw = vp.clientWidth || 320;
        const visRatio = Math.min(1, Math.max(0.14, vw / TRACK_W));
        const maxScroll = Math.max(1, TRACK_W - vw);
        const leftRatio = (vp.scrollLeft / maxScroll) * (1 - visRatio);
        winEl.style.left = `${(leftRatio * 100).toFixed(2)}%`;
        winEl.style.width = `${(visRatio * 100).toFixed(2)}%`;
      }
      vp.addEventListener('scroll', syncWindow);

      let vpDragging = false, vpStartX = 0, vpStartScroll = 0;
      vp.addEventListener('pointerdown', e => {
        if (e.button !== 0 && e.pointerType === 'mouse') return;
        vpDragging = true; vpDragMoved = false;
        vpStartX = e.clientX; vpStartScroll = vp.scrollLeft;
        vp.style.cursor = 'grabbing';
      });
      const onWinMove = e => {
        if (!vpDragging) return;
        const dx = e.clientX - vpStartX;
        if (Math.abs(dx) > 5) vpDragMoved = true;
        if (vpDragMoved) {
          vp.scrollLeft = Math.max(0, Math.min(TRACK_W - (vp.clientWidth || 320), vpStartScroll - dx));
          syncWindow();
        }
      };
      const onWinUp = () => {
        if (!vpDragging) return;
        vpDragging = false;
        vp.style.cursor = 'grab';
      };
      window.addEventListener('pointermove', onWinMove);
      window.addEventListener('pointerup', onWinUp);
      cleanupDragListeners = () => {
        window.removeEventListener('pointermove', onWinMove);
        window.removeEventListener('pointerup', onWinUp);
      };

      let dragging = false;
      function scrub(clientX) {
        const rect = miniWrap.getBoundingClientRect();
        const ratio = Math.max(0, Math.min(1, (clientX - rect.left) / rect.width));
        const vw = vp.clientWidth || 320;
        vp.scrollLeft = Math.max(0, Math.min(TRACK_W - vw, ratio * TRACK_W - vw / 2));
        syncWindow();
      }
      miniWrap.addEventListener('pointerdown', e => { dragging = true; miniWrap.setPointerCapture(e.pointerId); scrub(e.clientX); });
      miniWrap.addEventListener('pointermove', e => { if (dragging) scrub(e.clientX); });
      miniWrap.addEventListener('pointerup', () => { dragging = false; });

      if (typeof state.savedScrollLeft === 'number') {
        vp.scrollLeft = state.savedScrollLeft;
        state.savedScrollLeft = null;
      } else {
        const sel = segments.find(s => s.id === state.selectedId) || segments[0];
        vp.scrollLeft = Math.max(0, xOf((sel.startKm + sel.endKm) / 2) - (vp.clientWidth || 320) / 2);
      }
      syncWindow();
    }

    window.addEventListener('themechange', () => render(true));
    state.selectedId = pickDefaultSegmentId();
    render(false);
  </script>
</body>
</html>
"""


def _slim_segment(seg: dict) -> dict:
    return {
        "id": seg["id"],
        "label": seg["label"],
        "startKm": seg["startKm"],
        "endKm": seg["endKm"],
        "ascentM": seg["ascentM"],
        "descentM": seg["descentM"],
        "maxSlopePercent": seg.get("maxSlopePercent", seg.get("forward50mMaxPct")),
        "hazardScore": seg.get("hazardScore"),
        "priority": seg.get("priority", 0),
        "road": {"level": seg["road"]["level"], "tone": seg["road"]["tone"]},
        "conclusion": seg.get("conclusion"),
        "evidence": [{"type": e.get("type"), "category": e.get("category"), "summary": e.get("summary")} for e in seg.get("evidence", [])],
    }


def _slim_miniapp(rep: dict) -> dict:
    return {
        "routeName": rep["routeName"],
        "fileName": rep["fileName"],
        "distanceKm": rep["distanceKm"],
        "ascentM": rep["ascentM"],
        "overallLevel": rep["overallLevel"],
        "overallTone": rep["overallTone"],
        "conclusion": rep["conclusion"],
        "provenanceFlags": rep.get("provenanceFlags", []),
        "webEvidenceItems": rep.get("webEvidenceItems", []),
        "geoSummary": rep.get("geoSummary", {}),
        "viewAZones": [_slim_segment(s) for s in rep.get("viewAZones", [])],
        "profilePoints": [
            [round(float(p["distanceKm"]), 2), round(float(p["elevationM"]), 1)]
            for p in rep.get("profilePoints", [])
        ],
    }


def build_preview_html(bundle: dict) -> str:
    # Keep the HTML compact by omitting verbose raw markdown, duplicate riskSegments, and unused fields
    slim_bundle = {
        "engine": bundle["engine"],
        "track_count": bundle["track_count"],
        "tracks": [
            {
                "file_name": t["file_name"],
                "report_id": t["report_id"],
                "elapsed_s": t["elapsed_s"],
                "integrity": t["integrity"],
                "scores": t["scores"],
                "baseline_scores": t["baseline_scores"],
                "miniapp_report": _slim_miniapp(t["miniapp_report"]),
            }
            for t in bundle["tracks"]
        ],
    }
    encoded = json.dumps(slim_bundle, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    return HTML_TEMPLATE.replace("__BUNDLE_JSON__", encoded)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    bundle = json.loads(args.bundle.read_text(encoding="utf-8"))
    html = build_preview_html(bundle)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(html, encoding="utf-8")
    print(args.output.resolve())


if __name__ == "__main__":
    main()
