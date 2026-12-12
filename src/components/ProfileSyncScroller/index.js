function getInitialWidths() {
  try {
    var info =
      typeof wx.getWindowInfo === 'function' ? wx.getWindowInfo() : wx.getSystemInfoSync()
    var winW = info && info.windowWidth > 0 ? info.windowWidth : 375
    var rpx = winW / 750
    var vpW = Math.max(260, Math.round(718 * rpx))
    var mmW = Math.max(220, Math.round(666 * rpx))
    var mmLeft = Math.round(42 * rpx)
    return {
      viewportWidth: vpW,
      minimapWidth: mmW,
      minimapLeft: mmLeft
    }
  } catch (e) {
    return { viewportWidth: 359, minimapWidth: 333, minimapLeft: 21 }
  }
}

function computeTargetScrollLeft(focusCenterPx, trackWidth, viewportWidth) {
  var maxScroll = Math.max(0, trackWidth - viewportWidth)
  if (typeof focusCenterPx !== 'number' || focusCenterPx < 0 || maxScroll <= 0) {
    return 0
  }
  var desired = focusCenterPx - viewportWidth / 2
  if (desired < 0) return 0
  if (desired > maxScroll) return Math.round(maxScroll)
  return Math.round(desired)
}

var initialWidths = getInitialWidths()

Component({
  properties: {
    trackwidth: {
      type: Number,
      value: 760
    },
    minisvg: {
      type: String,
      value: ''
    },
    focusx: {
      type: Number,
      value: -1
    },
    focusseq: {
      type: Number,
      value: 0
    },
    refresh: {
      type: Number,
      value: 0
    }
  },

  data: {
    viewportWidth: initialWidths.viewportWidth,
    minimapWidth: initialWidths.minimapWidth,
    minimapLeft: initialWidths.minimapLeft,
    innerScrollLeft: 0,
    scrollWithAnim: false,
    syncState: {
      trackWidth: 760,
      viewportWidth: initialWidths.viewportWidth,
      minimapWidth: initialWidths.minimapWidth,
      minimapLeft: initialWidths.minimapLeft,
      scrollLeft: 0,
      cmdSeq: 0,
      animate: false,
      realScrollWidth: 0
    }
  },

  lifetimes: {
    attached: function () {
      this._cmdSeq = 0
      this._lastAppliedFocusSeq = -1
      this._nudgeFlag = false
      this._readyMeasured = false
      this._measureTimer = null
      this._settleTimers = []
      this._scrubActive = false
      this._chartTouching = false
      this._scrollEpoch = 0
    },
    ready: function () {
      var self = this
      this.measureContainers(true)
      this._measureTimer = setTimeout(function () {
        self.measureContainers(false)
      }, 240)
    },
    detached: function () {
      if (this._measureTimer) {
        clearTimeout(this._measureTimer)
        this._measureTimer = null
      }
      this.clearSettleTimers()
    }
  },

  observers: {
    'trackwidth, focusx, focusseq': function (trackwidth, focusx, focusseq) {
      var safeTrack = trackwidth > 1 ? trackwidth : 760
      var isNewFocusCommand = focusseq !== this._lastAppliedFocusSeq
      if (isNewFocusCommand) {
        this._lastAppliedFocusSeq = focusseq
        this._scrollEpoch = (this._scrollEpoch || 0) + 1
        this.clearSettleTimers()
        this.applyFocusScroll(safeTrack, focusx, true)
      } else {
        this.setData({
          syncState: {
            trackWidth: safeTrack,
            viewportWidth: this.data.viewportWidth,
            minimapWidth: this.data.minimapWidth,
            minimapLeft: this.data.minimapLeft,
            scrollLeft: this.data.syncState.scrollLeft,
            cmdSeq: this._cmdSeq,
            animate: false,
            realScrollWidth: 0
          }
        })
      }
    },
    refresh: function () {
      var self = this
      if (typeof wx.nextTick === 'function') {
        wx.nextTick(function () {
          self.measureContainers(false)
        })
      } else {
        this.measureContainers(false)
      }
    }
  },

  methods: {
    clearSettleTimers: function () {
      if (!this._settleTimers || !this._settleTimers.length) return
      for (var i = 0; i < this._settleTimers.length; i += 1) {
        clearTimeout(this._settleTimers[i])
      }
      this._settleTimers = []
    },

    scheduleSettleChecks: function (delays) {
      var self = this
      this.clearSettleTimers()
      for (var i = 0; i < delays.length; i += 1) {
        ;(function (delayMs) {
          var t = setTimeout(function () {
            self.syncRealScrollOffset()
          }, delayMs)
          self._settleTimers.push(t)
        })(delays[i])
      }
    },

    syncRealScrollOffset: function () {
      if (this._scrubActive || this._chartTouching) return
      var self = this
      var epoch = this._scrollEpoch
      var query = this.createSelectorQuery()
      query.select('#pss-scroll').scrollOffset()
      query.select('#pss-vp').boundingClientRect()
      query.select('#pss-mm').boundingClientRect()
      query.exec(function (res) {
        if (self._scrubActive || self._chartTouching || epoch !== self._scrollEpoch) return
        var scrollInfo = res && res[0]
        var vpRect = res && res[1]
        var mmRect = res && res[2]
        if (!scrollInfo || typeof scrollInfo.scrollLeft !== 'number') return

        var nextVp =
          vpRect && vpRect.width > 0 ? Math.round(vpRect.width) : self.data.viewportWidth
        var nextMm =
          mmRect && mmRect.width > 0 ? Math.round(mmRect.width) : self.data.minimapWidth
        var nextMmLeft =
          mmRect && typeof mmRect.left === 'number' ? mmRect.left : self.data.minimapLeft
        var propTrack = self.properties.trackwidth > 1 ? self.properties.trackwidth : 760
        var realTrackW =
          scrollInfo.scrollWidth && scrollInfo.scrollWidth > 1
            ? Math.round(scrollInfo.scrollWidth)
            : propTrack
        var maxScroll = Math.max(0, realTrackW - nextVp)
        var realLeft = Math.max(0, Math.min(maxScroll, scrollInfo.scrollLeft))

        self._cmdSeq = (self._cmdSeq || 0) + 1
        var patch = {
          syncState: {
            trackWidth: propTrack,
            viewportWidth: nextVp,
            minimapWidth: nextMm,
            minimapLeft: nextMmLeft,
            scrollLeft: realLeft,
            cmdSeq: self._cmdSeq,
            animate: true,
            realScrollWidth: realTrackW
          }
        }
        var widthChanged =
          nextVp !== self.data.viewportWidth ||
          nextMm !== self.data.minimapWidth ||
          Math.abs(nextMmLeft - self.data.minimapLeft) > 0.5
        if (widthChanged) {
          patch.viewportWidth = nextVp
          patch.minimapWidth = nextMm
          patch.minimapLeft = nextMmLeft
        }
        self.setData(patch)
        if (widthChanged) {
          self.triggerEvent('metrics', {
            viewportWidth: nextVp,
            minimapWidth: nextMm
          })
        }
      })
    },

    onWxsChartTouchStart: function () {
      this._chartTouching = true
      this._scrollEpoch = (this._scrollEpoch || 0) + 1
      this.clearSettleTimers()
    },

    onWxsChartTouchEnd: function () {
      this._chartTouching = false
      if (this._scrubActive) return
      this.scheduleSettleChecks([75, 220])
    },

    onWxsScrollPulse: function () {
      if (this._scrubActive || this._chartTouching) return
      this._scrollEpoch = (this._scrollEpoch || 0) + 1
      this.scheduleSettleChecks([85, 220])
    },

    applyFocusScroll: function (trackWidth, focusCenterPx, forceNudge) {
      var vpW = this.data.viewportWidth
      var target = computeTargetScrollLeft(focusCenterPx, trackWidth, vpW)
      this._cmdSeq = (this._cmdSeq || 0) + 1
      var scrollLeftVal = target
      if (forceNudge && Math.abs(this.data.innerScrollLeft - target) < 0.05) {
        this._nudgeFlag = !this._nudgeFlag
        scrollLeftVal = target + (this._nudgeFlag ? 0.01 : 0.02)
      }
      this.setData({
        scrollWithAnim: false,
        innerScrollLeft: scrollLeftVal,
        syncState: {
          trackWidth: trackWidth,
          viewportWidth: vpW,
          minimapWidth: this.data.minimapWidth,
          minimapLeft: this.data.minimapLeft,
          scrollLeft: target,
          cmdSeq: this._cmdSeq,
          animate: false,
          realScrollWidth: 0
        }
      })
    },

    measureContainers: function (isInitialReady) {
      var self = this
      var query = this.createSelectorQuery()
      query.select('#pss-vp').boundingClientRect()
      query.select('#pss-mm').boundingClientRect()
      query.exec(function (res) {
        var vpRect = res && res[0]
        var mmRect = res && res[1]
        var nextVp = vpRect && vpRect.width > 0 ? Math.round(vpRect.width) : self.data.viewportWidth
        var nextMm = mmRect && mmRect.width > 0 ? Math.round(mmRect.width) : self.data.minimapWidth
        var nextMmLeft =
          mmRect && typeof mmRect.left === 'number' ? mmRect.left : self.data.minimapLeft
        var widthChanged =
          nextVp !== self.data.viewportWidth ||
          nextMm !== self.data.minimapWidth ||
          Math.abs(nextMmLeft - self.data.minimapLeft) > 0.5

        var shouldApplyInitialFocus =
          isInitialReady && !self._readyMeasured && self.properties.focusx >= 0
        self._readyMeasured = true

        if (widthChanged || shouldApplyInitialFocus) {
          var safeTrack = self.properties.trackwidth > 1 ? self.properties.trackwidth : 760
          if (shouldApplyInitialFocus) {
            var target = computeTargetScrollLeft(self.properties.focusx, safeTrack, nextVp)
            self._cmdSeq = (self._cmdSeq || 0) + 1
            self._nudgeFlag = !self._nudgeFlag
            self.setData({
              viewportWidth: nextVp,
              minimapWidth: nextMm,
              minimapLeft: nextMmLeft,
              scrollWithAnim: false,
              innerScrollLeft: target + (self._nudgeFlag ? 0.01 : 0.02),
              syncState: {
                trackWidth: safeTrack,
                viewportWidth: nextVp,
                minimapWidth: nextMm,
                minimapLeft: nextMmLeft,
                scrollLeft: target,
                cmdSeq: self._cmdSeq,
                animate: false,
                realScrollWidth: 0
              }
            })
          } else {
            self.setData({
              viewportWidth: nextVp,
              minimapWidth: nextMm,
              minimapLeft: nextMmLeft,
              syncState: {
                trackWidth: safeTrack,
                viewportWidth: nextVp,
                minimapWidth: nextMm,
                minimapLeft: nextMmLeft,
                scrollLeft: self.data.syncState.scrollLeft,
                cmdSeq: self._cmdSeq || 0,
                animate: false,
                realScrollWidth: 0
              }
            })
          }
          if (widthChanged) {
            self.triggerEvent('metrics', {
              viewportWidth: nextVp,
              minimapWidth: nextMm
            })
          }
        }
      })
    },

    onWxsScrub: function (payload) {
      if (!payload || typeof payload.scrollLeft !== 'number') return
      this._scrubActive = true
      this._scrollEpoch = (this._scrollEpoch || 0) + 1
      this.clearSettleTimers()
      var nextLeft = payload.scrollLeft
      var wantAnim = !!payload.animate
      var sameAsLast = Math.abs(nextLeft - this.data.innerScrollLeft) < 0.5
      if (sameAsLast && !payload.force) return
      if (sameAsLast) {
        this._nudgeFlag = !this._nudgeFlag
        nextLeft = nextLeft + (this._nudgeFlag ? 0.01 : 0.02)
      }
      var self = this
      if (wantAnim && !this.data.scrollWithAnim) {
        // Arm scroll-with-animation first so WeChat iOS always applies smooth scrolling
        var epoch = this._scrollEpoch
        this.setData({ scrollWithAnim: true }, function () {
          if (epoch !== self._scrollEpoch) return
          self.setData({ innerScrollLeft: nextLeft })
        })
        return
      }
      if (!wantAnim && this.data.scrollWithAnim) {
        this.setData({
          scrollWithAnim: false,
          innerScrollLeft: nextLeft
        })
        return
      }
      this.setData({
        innerScrollLeft: nextLeft
      })
    },

    onWxsScrubEnd: function (payload) {
      this._scrubActive = false
      var wasAnimatedTap = !!(payload && payload.animated)
      if (!this.data.scrollWithAnim) {
        this.setData({ scrollWithAnim: true })
      }
      this.scheduleSettleChecks([wasAnimatedTap ? 500 : 340])
    }
  }
})
