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
      top: -2px;
      height: 52px;
      border: 2px solid #28483d;
      border-radius: 6px;
      background: rgba(40, 72, 61, 0.12);
      pointer-events: none;
      z-index: 2;
    }
    .badge-safe { color: #4d7d66; background: rgba(77, 125, 102, 0.11); }
    .badge-caution { color: #826227; background: rgba(181, 139, 60, 0.12); }
    .badge-uncertain { color: #bc6c4d; background: rgba(188, 108, 77, 0.12); }
    .badge-critical { color: #a64b42; background: rgba(166, 75, 66, 0.11); }
    .badge-unknown { color: #6d726e; background: #edf1ed; }

    .phys-red { color: #a64b42; background: rgba(166, 75, 66, 0.10); }
    .phys-yellow { color: #826227; background: rgba(181, 139, 60, 0.12); }
    .phys-blue { color: #28483d; background: rgba(40, 72, 61, 0.09); }
    .phys-green { color: #4d7d66; background: rgba(77, 125, 102, 0.10); }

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
    <!-- Left panel: Track Switcher + Three-Layer Summary -->
    <div class="w-full lg:w-80 shrink-0 space-y-3 text-xs">
      <div class="bg-[var(--card)] border border-[var(--border)] rounded-xl p-4 space-y-3">
        <div>
          <div class="font-semibold text-sm text-[var(--foreground)]">Open-Geo v7 实测轨迹切换</div>
          <div class="text-[var(--muted-foreground)] mt-1 leading-relaxed">
            零爬虫开源地信引擎（Copernicus DEM + OSM 空间路网 + OSM 真人历史 GPS v0.6 + Nominatim 坐标锚定），按既有黄金分割 UI/UX 渲染。
          </div>
        </div>
        <div id="track-selector" class="space-y-2"></div>
      </div>

      <div id="track-meta-card" class="bg-[var(--card)] border border-[var(--border)] rounded-xl p-4 space-y-2"></div>
    </div>

    <!-- Right panel: Golden-Ratio Mini Program Phone Shell -->
    <div class="w-full flex justify-center">
      <div class="mp-shell">
        <div class="mp-nav">
          <span class="t-md text-[#1d2924] w-12 leading-none">‹</span>
          <span class="t-sm font-semibold text-[#1d2924]">Trail Intelligence</span>
          <button id="open-sheet-btn" type="button" class="mp-capsule" title="查看溯源体检与 L1 旁证">
            <span>•••</span><span class="opacity-30">|</span><span>◎</span>
          </button>
        </div>

        <div id="mp-body" class="mp-scroll no-scrollbar"></div>

        <div id="sheet-layer" class="sheet-layer">
          <div id="sheet-scrim" class="absolute inset-0 bg-[#1d2924]/25"></div>
          <div id="sheet-panel" class="sheet-panel">
            <button id="sheet-handle" type="button" class="w-full py-2 flex justify-center cursor-pointer" aria-label="展开或收起">
              <span class="w-9 h-1 rounded-full bg-[#dfe5e1]"></span>
            </button>
            <div class="flex items-center justify-between mb-2">
              <strong class="t-md font-semibold text-[#1d2924]">溯源体检与公开旁证</strong>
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

    const state = {
      trackIndex: 0,
      viewMode: 'zone', // 'zone' (View A) | 'km5' (View B)
      selectedId: null,
      savedScrollLeft: null
    };
    let cleanupDragListeners = null;

    const mpBody = document.getElementById('mp-body');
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
      const report = currentReport();
      return state.viewMode === 'km5' ? report.fixedDistanceSegments : report.viewAZones;
    }

    function pickDefaultSegmentId() {
      const segs = activeSegments();
      const sorted = [...segs].sort((a, b) => (b.priority - a.priority) || ((b.hazardScore || 0) - (a.hazardScore || 0)));
      return sorted[0]?.id || segs[0]?.id;
    }

    function pickOverlappingSegmentId(prevSeg, targetSegments) {
      if (!prevSeg || !targetSegments.length) return pickDefaultSegmentId();
      let best = targetSegments[0];
      let bestOverlap = -1;
      for (const seg of targetSegments) {
        const overlap = Math.min(prevSeg.endKm, seg.endKm) - Math.max(prevSeg.startKm, seg.startKm);
        if (overlap > bestOverlap) {
          bestOverlap = overlap;
          best = seg;
        }
      }
      return bestOverlap > 0 ? best.id : pickDefaultSegmentId();
    }

    function escapeHtml(str) {
      return String(str ?? '').replace(/[&<>"']/g, ch => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));
    }

    function renderSidebar() {
      trackSelectorEl.innerHTML = BUNDLE.tracks.map((item, idx) => {
        const rep = item.miniapp_report;
        const active = idx === state.trackIndex;
        const borderCls = active ? 'border-[#28483d] bg-[var(--accent)]/40 ring-1 ring-[#28483d]' : 'border-[var(--border)] hover:bg-[var(--accent)]/20';
        return `
          <button type="button" data-track-idx="${idx}" class="w-full text-left rounded-lg border p-2.5 transition cursor-pointer ${borderCls}">
            <div class="flex items-center justify-between gap-2">
              <span class="font-semibold text-[var(--foreground)] truncate">${escapeHtml(rep.fileName.replace(/\.gpx$/i, ''))}</span>
              <span class="shrink-0 font-mono font-semibold" style="color:${TONE_COLOR[rep.overallTone]}">${rep.overallBadge} ${rep.overallScore}</span>
            </div>
            <div class="text-[var(--muted-foreground)] mt-1 truncate">${escapeHtml(rep.routeName)}</div>
            <div class="text-[var(--muted-foreground)] mt-1 flex flex-wrap gap-x-2 gap-y-0.5 font-mono">
              <span>${rep.distanceKm}km</span>
              <span>↑${rep.ascentM}m</span>
              <span>OSM ${rep.geoSummary.osmMatchPct}%</span>
              <span>L3 ${rep.geoSummary.traceCoveragePct}%</span>
            </div>
          </button>
        `;
      }).join('');

      trackSelectorEl.querySelectorAll('[data-track-idx]').forEach(btn => {
        btn.addEventListener('click', () => {
          state.trackIndex = Number(btn.dataset.trackIdx);
          state.viewMode = 'zone';
          state.selectedId = pickDefaultSegmentId();
          state.savedScrollLeft = null;
          render(false);
        });
      });

      const item = currentBundleItem();
      const rep = item.miniapp_report;
      const gs = rep.geoSummary;
      const base = item.baseline_scores;
      const cand = item.scores;
      trackMetaEl.innerHTML = `
        <div class="font-semibold text-[var(--foreground)]">三层解耦对比与实测核验</div>
        <div class="grid grid-cols-2 gap-2 pt-1">
          <div class="rounded-lg border border-[var(--border)] p-2">
            <div class="text-[var(--muted-foreground)]">主通险 (v7)</div>
            <div class="font-mono font-bold text-sm mt-0.5" style="color:${TONE_COLOR[rep.overallTone]}">${cand.primary_hazard_risk} ${cand.primary_hazard_badge}</div>
            <div class="text-[var(--muted-foreground)] mt-0.5">Baseline: ${base.primary_hazard_risk}</div>
          </div>
          <div class="rounded-lg border border-[var(--border)] p-2">
            <div class="text-[var(--muted-foreground)]">体能参考（单列）</div>
            <div class="font-mono font-bold text-sm mt-0.5 text-[var(--foreground)]">${cand.physical_reference_score} ${cand.physical_reference_badge}</div>
            <div class="text-[var(--muted-foreground)] mt-0.5">不混入主通险</div>
          </div>
        </div>
        <div class="space-y-1 text-[var(--muted-foreground)] pt-1 leading-relaxed">
          <div>• <strong>路况 × 前进地形</strong>：${cand.trail_risk} × ${cand.terrain_risk}（耦合极危 ${cand.coupled_danger_segments} 段）</div>
          <div>• <strong>OSM 路网</strong>：${gs.osmMatchPct}% 贴合 · 最远公路 ${gs.maxBailoutKm ?? '>3'} km${gs.osmSparse ? '（底图稀疏）' : ''}</div>
          <div>• <strong>L3 真人 GPS</strong>：总重合 ${gs.traceCoveragePct}% · 近3年 ${gs.recent3yTraceCount} 条 (${gs.recent3yCoveragePct}%)${gs.latestVerifiedYear ? ` · 最新 ${gs.latestVerifiedYear}` : ''}</div>
          <div>• <strong>DEM 核验</strong>：MAE ${gs.demMaeM ?? '—'} m · ±60m 最大侧坡 ${gs.demCrossMaxPct ?? '—'}%</div>
          <div>• <strong>Integrity 校验</strong>：<span class="font-mono text-[#4d7d66] font-semibold">${item.integrity.status}</span>（${item.elapsed_s}s）</div>
        </div>
        <button id="sidebar-sheet-btn" type="button" class="w-full mt-1 py-2 px-3 rounded-lg border border-[var(--border)] bg-[var(--secondary)] text-[var(--secondary-foreground)] font-medium cursor-pointer hover:opacity-90">
          查看完整溯源体检 & L1 旁证 (${rep.webEvidenceItems.length})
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
      `).join('') || '<div class="t-sm text-[#7f8b85] py-2">无预置 L1 网页旁证（纯开源空间图层模式）</div>';

      sheetRecords.innerHTML = `
        <div class="t-sm font-semibold text-[#52615a] mt-1 mb-1">GPX 溯源与 DEM 核验</div>
        ${flagsHtml}
        <div class="t-sm font-semibold text-[#52615a] mt-3 mb-1">L1 公开路况旁证</div>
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

    document.getElementById('open-sheet-btn').addEventListener('click', openSheet);
    document.getElementById('sheet-scrim').addEventListener('click', closeSheet);
    document.getElementById('sheet-close').addEventListener('click', closeSheet);
    document.getElementById('sheet-handle').addEventListener('click', () => sheetPanel.classList.toggle('expanded'));

    function render(preserveScroll = false) {
      if (cleanupDragListeners) {
        cleanupDragListeners();
        cleanupDragListeners = null;
      }
      const prevTop = preserveScroll ? mpBody.scrollTop : 0;
      const report = currentReport();
      const segments = activeSegments();
      if (!state.selectedId || !segments.some(s => s.id === state.selectedId)) {
        state.selectedId = pickDefaultSegmentId();
      }
      const sel = segments.find(s => s.id === state.selectedId) || segments[0];
      const TRACK_W = Math.max(760, Math.min(1320, Math.round(report.distanceKm * 24 + 40)));

      const hardAlertsHtml = (report.hardAlerts && report.hardAlerts.length > 0) ? `
        <div class="rounded-lg border-l-[3px] border-[#a64b42] bg-[#a64b42]/[0.07]" style="margin-bottom: 21px; padding: 13px;">
          <div class="t-sm font-semibold text-[#a64b42]">独立预警 · 不计入地形/通险分</div>
          ${report.hardAlerts.map(a => `<div class="t-sm text-[#1d2924] leading-relaxed" style="margin-top: 8px;">${escapeHtml(a)}</div>`).join('')}
        </div>
      ` : '';

      const rp = sel.relativePhysical;
      const physBadgeHtml = rp ? `
        <span class="inline-block rounded-lg t-sm font-medium leading-snug phys-${rp.color}" style="padding: 4px 8px;">
          ${rp.emoji} ${escapeHtml(rp.tier)} ${rp.ratio}×（占${rp.effortSharePct}%）
        </span>
      ` : '';

      const metricParts = [
        `前进50m最大坡 ${sel.forward50mMaxPct ?? sel.maxSlopePercent ?? '未知'}%`,
        `爬升 ${sel.ascentM} m`,
        `下降 ${sel.descentM} m`,
        ...(sel.osmMatchPct != null ? [`OSM ${Math.round(sel.osmMatchPct)}%`] : []),
        ...(sel.bailoutKm != null ? [`公路 ${sel.bailoutKm} km`] : [])
      ];

      mpBody.innerHTML = `
        <div style="padding: 13px 21px 21px;">
          <div style="margin-bottom: 21px;">
            <div class="t-md font-semibold text-[#1d2924] leading-snug">${escapeHtml(report.routeName)}</div>
            <div class="t-sm text-[#7f8b85]" style="margin-top: 8px;">
              ${report.distanceKm} km · 累计爬升 ${report.ascentM.toLocaleString()} m · 最高海拔 ${Math.round(report.eleMaxM).toLocaleString()} m
            </div>
          </div>

          <div style="margin-bottom: 21px;">
            <div class="t-lg font-bold leading-tight" style="color: ${TONE_COLOR[report.overallTone]};">${escapeHtml(report.overallLevel)}</div>
            <div class="t-sm font-medium text-[#1d2924] leading-relaxed" style="margin-top: 8px;">${escapeHtml(report.conclusion)}</div>
          </div>

          ${hardAlertsHtml}

          <!-- Full-width Scrollable Profile (split by risk zones or 5km) + Minimap -->
          <div style="margin-left: -21px; margin-right: -21px;">
            <div id="epw-viewport" class="w-full border-t border-[#dfe5e1] bg-transparent overflow-x-auto no-scrollbar cursor-grab select-none">
              <div class="relative" style="width: ${TRACK_W}px;">
                <div class="relative bg-[#fbfcfa] border-b border-[#dfe5e1]" style="width: ${TRACK_W}px; height: 156px;">
                  <canvas id="epw-main" style="width: ${TRACK_W}px; height: 156px; display: block;"></canvas>
                  <div id="epw-hits"></div>
                </div>
                <span id="epw-start-dot" class="absolute w-[10px] h-[10px] rounded-full bg-white border-2 border-[#28483d] pointer-events-none z-10" style="left: 20px; top: 146px; transform: translate(-50%, -50%); box-shadow: 0 2px 6px rgba(29, 41, 36, 0.32);"></span>
                <span id="epw-finish-dot" class="absolute w-[10px] h-[10px] rounded-full bg-white border-2 border-[#a64b42] pointer-events-none z-10" style="left: ${TRACK_W - 20}px; top: 112px; transform: translate(-50%, -50%); box-shadow: 0 2px 6px rgba(29, 41, 36, 0.32);"></span>
                <div id="epw-axis" class="relative h-[30px] bg-transparent"></div>
              </div>
            </div>

            <div id="epw-minimap" class="relative h-[48px] border border-[#dfe5e1] rounded-lg bg-[#edf1ed] cursor-pointer select-none" style="margin: 13px 21px 0;">
              <div class="absolute inset-0 rounded-lg overflow-hidden">
                <canvas id="epw-mini" style="width: 100%; height: 48px; display: block;"></canvas>
              </div>
              <div id="epw-window" class="minimap-window"></div>
            </div>

            <div class="flex items-center justify-between" style="margin: 13px 21px 0;">
              <div class="inline-flex p-0.5 rounded-lg border border-[#dfe5e1] bg-[#edf1ed]">
                <button type="button" data-view="zone" class="px-2 py-1 rounded-md t-sm cursor-pointer ${state.viewMode === 'zone' ? 'bg-white text-[#1d2924] font-semibold shadow-sm' : 'text-[#52615a]'}">视图A · 按通险切段</button>
                <button type="button" data-view="km5" class="px-2 py-1 rounded-md t-sm cursor-pointer ${state.viewMode === 'km5' ? 'bg-white text-[#1d2924] font-semibold shadow-sm' : 'text-[#52615a]'}">视图B · 每5km</button>
              </div>
              <span class="t-sm text-[#7f8b85]">共 ${segments.length} 段</span>
            </div>
          </div>

          <!-- Bottom segment detail card (strict 8px / 13px / 21px spacing) -->
          <div class="bg-white border border-[#dfe5e1] rounded-2xl shadow-sm" style="margin-top: 21px; padding: 21px;">
            <div class="t-md font-semibold text-[#8c8c8c] leading-snug">
              ${escapeHtml(sel.anchorTitle ? `${sel.label} · ${sel.anchorTitle}` : sel.label)}
            </div>
            <div class="flex flex-wrap items-center gap-2" style="margin: 13px 0;">
              <span class="inline-block rounded-lg t-md font-semibold leading-tight badge-${sel.road.tone}" style="padding: 8px 13px;">
                ${sel.hazardBadge ? `${sel.hazardBadge} ` : ''}${escapeHtml(sel.road.level)} ${sel.hazardScore ?? ''}
              </span>
              ${physBadgeHtml}
            </div>
            <div class="t-sm font-medium text-[#1d2924] leading-relaxed tracking-[0.06em]" style="margin-top: 8px;">${escapeHtml(sel.conclusion)}</div>
            <div class="t-sm text-[#7f8b85]" style="margin-top: 8px;">${escapeHtml(metricParts.join(' · '))}</div>

            <div class="border-t border-[#edf1ee]" style="margin-top: 13px; padding-top: 8px;">
              ${sel.evidence.map((ev, idx) => `
                <div class="flex items-center ${idx < sel.evidence.length - 1 ? 'border-b border-[#edf1ee]' : ''}" style="padding: 8px 0 ${idx < sel.evidence.length - 1 ? '8px' : '0'};">
                  <span class="shrink-0 w-2 h-2 rounded-full" style="margin-right: 8px; background:${DOT_COLOR[ev.type] || '#6d726e'};"></span>
                  <div class="min-w-0 flex-1">
                    <div class="t-sm text-[#1d2924] leading-relaxed">${escapeHtml(ev.summary)}</div>
                  </div>
                </div>
              `).join('')}
            </div>

            ${sel.advice && sel.advice !== sel.conclusion ? `
              <div class="border-t border-[#edf1ee] t-sm text-[#52615a] leading-relaxed" style="margin-top: 13px; padding-top: 8px;">
                <strong class="text-[#28483d]">行动建议：</strong>${escapeHtml(sel.advice)}
              </div>
            ` : ''}
          </div>

          <div class="text-left t-sm text-[#7f8b85]" style="padding: 21px 0 0;">本报告不能替代当地向导、实时天气、封路公告和个人现场决策。</div>
        </div>
      `;

      mpBody.querySelectorAll('[data-view]').forEach(btn => {
        btn.addEventListener('click', () => {
          const nextMode = btn.dataset.view;
          if (nextMode === state.viewMode) return;
          const prevSeg = sel;
          const vpNow = document.getElementById('epw-viewport');
          state.savedScrollLeft = vpNow ? vpNow.scrollLeft : null;
          state.viewMode = nextMode;
          state.selectedId = pickOverlappingSegmentId(prevSeg, activeSegments());
          render(true);
        });
      });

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
        const x1 = xOf(seg.startKm), x2 = xOf(seg.endKm);
        const fillLeft = idx === 0 ? 0 : x1;
        const fillRight = idx === segments.length - 1 ? TRACK_W : x2;
        const active = seg.id === state.selectedId;
        ctx.fillStyle = active ? TONE_BG_ACTIVE[seg.road.tone] : TONE_BG[seg.road.tone];
        ctx.fillRect(fillLeft, 0, Math.max(1, fillRight - fillLeft), baseY);
        if (active) {
          ctx.fillStyle = TONE_COLOR[seg.road.tone];
          ctx.fillRect(fillLeft, 0, Math.max(1, fillRight - fillLeft), 3);
        }
        if (seg.startKm > 0) {
          ctx.save(); ctx.strokeStyle = 'rgba(29,41,36,0.14)'; ctx.setLineDash([3, 3]);
          ctx.beginPath(); ctx.moveTo(x1, 4); ctx.lineTo(x1, baseY); ctx.stroke(); ctx.restore();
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
        const rawL = xOf(seg.startKm), rawR = xOf(seg.endKm);
        const l = idx === 0 ? 0 : rawL;
        const r = idx === segments.length - 1 ? TRACK_W : rawR;
        const w = Math.max(16, r - l);
        const active = seg.id === state.selectedId;
        const c = TONE_COLOR[seg.road.tone];
        return `<div data-hit="${seg.id}" class="absolute top-0 bottom-0 cursor-pointer rounded" style="left:${l}px;width:${w}px;border:2px solid ${active ? c : 'transparent'};"></div>`;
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
      const mpX = 8, mpY = 7, mPlotW = mw - mpX * 2, mPlotH = MINI_H - mpY * 2;
      const mx = km => mpX + (km / totalKm) * mPlotW;
      const my = e => mpY + (1 - (e - minE) / spanE) * mPlotH;
      mctx.beginPath();
      profilePoints.forEach((p, i) => i === 0 ? mctx.moveTo(mx(p.distanceKm), my(p.elevationM)) : mctx.lineTo(mx(p.distanceKm), my(p.elevationM)));
      mctx.lineTo(mx(profilePoints[profilePoints.length - 1].distanceKm), MINI_H - mpY); mctx.lineTo(mx(profilePoints[0].distanceKm), MINI_H - mpY); mctx.closePath();
      mctx.fillStyle = 'rgba(40,72,61,0.09)'; mctx.fill();
      mctx.lineWidth = 2.2; mctx.lineCap = 'round';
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
    rp = seg.get("relativePhysical")
    slim_rp = (
        {
            "emoji": rp["emoji"],
            "color": rp["color"],
            "tier": rp["tier"],
            "ratio": rp["ratio"],
            "effortSharePct": rp["effortSharePct"],
        }
        if isinstance(rp, dict)
        else None
    )
    return {
        "id": seg["id"],
        "label": seg["label"],
        "anchorTitle": seg.get("anchorTitle"),
        "startKm": seg["startKm"],
        "endKm": seg["endKm"],
        "ascentM": seg["ascentM"],
        "descentM": seg["descentM"],
        "forward50mMaxPct": seg.get("forward50mMaxPct", seg.get("maxSlopePercent")),
        "osmMatchPct": seg.get("osmMatchPct"),
        "bailoutKm": seg.get("bailoutKm"),
        "hazardBadge": seg.get("hazardBadge"),
        "hazardScore": seg.get("hazardScore"),
        "priority": seg.get("priority", 0),
        "road": {"level": seg["road"]["level"], "tone": seg["road"]["tone"]},
        "relativePhysical": slim_rp,
        "conclusion": seg.get("conclusion"),
        "advice": seg.get("advice"),
        "evidence": [{"type": e.get("type"), "summary": e.get("summary")} for e in seg.get("evidence", [])],
    }


def _slim_miniapp(rep: dict) -> dict:
    return {
        "routeName": rep["routeName"],
        "fileName": rep["fileName"],
        "distanceKm": rep["distanceKm"],
        "ascentM": rep["ascentM"],
        "eleMaxM": rep["eleMaxM"],
        "overallScore": rep["overallScore"],
        "overallBadge": rep["overallBadge"],
        "overallLevel": rep["overallLevel"],
        "overallTone": rep["overallTone"],
        "conclusion": rep["conclusion"],
        "hardAlerts": rep.get("hardAlerts", []),
        "provenanceFlags": rep.get("provenanceFlags", []),
        "webEvidenceItems": rep.get("webEvidenceItems", []),
        "geoSummary": rep.get("geoSummary", {}),
        "viewAZones": [_slim_segment(s) for s in rep.get("viewAZones", [])],
        "fixedDistanceSegments": [_slim_segment(s) for s in rep.get("fixedDistanceSegments", [])],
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
