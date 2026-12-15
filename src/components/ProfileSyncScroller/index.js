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
    revealleft: {
      type: Number,
      value: 0
    },
    revealright: {
      type: Number,
      value: 0
    },
    revealdir: {
      type: Number,
      value: 0
    },
    revealseq: {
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
    syncState: {
      trackWidth: 760,
      viewportWidth: initialWidths.viewportWidth,
      minimapWidth: initialWidths.minimapWidth,
      minimapLeft: initialWidths.minimapLeft,
      scrollLeft: 0,
      cmdMode: 'focus',
      boxLeft: 0,
      boxRight: 0,
      dir: 0,
      cmdSeq: 0
    }
  },

  lifetimes: {
    created: function () {
      this._cmdSeq = 0
      this._lastAppliedFocusSeq = -1
      this._lastAppliedRevealSeq = 0
      this._readyMeasured = false
      this._measureTimer = null
      this._isAttached = false
    },
    attached: function () {
      this._isAttached = true
    },
    ready: function () {
      var self = this
      this.measureContainers(true)
      this._measureTimer = setTimeout(function () {
        if (!self._isAttached) return
        self.measureContainers(false)
      }, 240)
    },
    detached: function () {
      this._isAttached = false
      if (this._measureTimer) {
        clearTimeout(this._measureTimer)
        this._measureTimer = null
      }
    }
  },

  observers: {
    'trackwidth, focusx, focusseq': function (trackwidth, focusx, focusseq) {
      var safeTrack = trackwidth > 1 ? trackwidth : 760
      var isNewFocusCommand = focusseq !== this._lastAppliedFocusSeq
      if (isNewFocusCommand) {
        this._lastAppliedFocusSeq = focusseq
        this.applyFocusScroll(safeTrack, focusx)
      } else {
        this.setData({
          syncState: {
            trackWidth: safeTrack,
            viewportWidth: this.data.viewportWidth,
            minimapWidth: this.data.minimapWidth,
            minimapLeft: this.data.minimapLeft,
            scrollLeft: this.data.syncState.scrollLeft,
            cmdMode: 'focus',
            boxLeft: 0,
            boxRight: 0,
            dir: 0,
            cmdSeq: this._cmdSeq || 0
          }
        })
      }
    },
    'revealleft, revealright, revealdir, revealseq': function (
      revealleft,
      revealright,
      revealdir,
      revealseq
    ) {
      if (!revealseq || revealseq === this._lastAppliedRevealSeq) return
      this._lastAppliedRevealSeq = revealseq
      var safeTrack = this.properties.trackwidth > 1 ? this.properties.trackwidth : 760
      this._cmdSeq = (this._cmdSeq || 0) + 1
      this.setData({
        syncState: {
          trackWidth: safeTrack,
          viewportWidth: this.data.viewportWidth,
          minimapWidth: this.data.minimapWidth,
          minimapLeft: this.data.minimapLeft,
          scrollLeft: this.data.syncState.scrollLeft,
          cmdMode: 'reveal',
          boxLeft: typeof revealleft === 'number' ? revealleft : 0,
          boxRight: typeof revealright === 'number' ? revealright : 0,
          dir: typeof revealdir === 'number' ? revealdir : 0,
          cmdSeq: this._cmdSeq
        }
      })
    },
    refresh: function () {
      var self = this
      if (!this._isAttached) return
      if (typeof wx.nextTick === 'function') {
        wx.nextTick(function () {
          if (!self._isAttached) return
          self.measureContainers(false)
        })
      } else {
        this.measureContainers(false)
      }
    }
  },

  methods: {
    applyFocusScroll: function (trackWidth, focusCenterPx) {
      var vpW = this.data.viewportWidth
      var target = computeTargetScrollLeft(focusCenterPx, trackWidth, vpW)
      this._cmdSeq = (this._cmdSeq || 0) + 1
      this.setData({
        syncState: {
          trackWidth: trackWidth,
          viewportWidth: vpW,
          minimapWidth: this.data.minimapWidth,
          minimapLeft: this.data.minimapLeft,
          scrollLeft: target,
          cmdMode: 'focus',
          boxLeft: 0,
          boxRight: 0,
          dir: 0,
          cmdSeq: this._cmdSeq
        }
      })
    },

    measureContainers: function (isInitialReady) {
      var self = this
      if (!this._isAttached) return
      var query = this.createSelectorQuery()
      query.select('#pss-vp').boundingClientRect()
      query.select('#pss-mm').boundingClientRect()
      query.exec(function (res) {
        if (!self._isAttached) return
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
            self.setData({
              viewportWidth: nextVp,
              minimapWidth: nextMm,
              minimapLeft: nextMmLeft,
              syncState: {
                trackWidth: safeTrack,
                viewportWidth: nextVp,
                minimapWidth: nextMm,
                minimapLeft: nextMmLeft,
                scrollLeft: target,
                cmdMode: 'focus',
                boxLeft: 0,
                boxRight: 0,
                dir: 0,
                cmdSeq: self._cmdSeq
              }
            })
          } else {
            // Preserve WXS scrollX by keeping cmdSeq unchanged on container measurement updates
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
                cmdMode: 'focus',
                boxLeft: 0,
                boxRight: 0,
                dir: 0,
                cmdSeq: self._cmdSeq || 0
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
    }
  }
})
