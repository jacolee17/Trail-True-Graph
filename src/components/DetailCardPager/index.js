function getInitialStepPx(gapPx) {
  var safeGap = typeof gapPx === 'number' && gapPx >= 0 ? gapPx : 32
  try {
    var info =
      typeof wx.getWindowInfo === 'function' ? wx.getWindowInfo() : wx.getSystemInfoSync()
    var winW = info && info.windowWidth > 0 ? info.windowWidth : 375
    var rpx = winW / 750
    // Report page has 42rpx horizontal padding on each side => card width is 666rpx
    var cardW = Math.round(666 * rpx)
    return cardW + safeGap
  } catch (e) {
    return 333 + safeGap
  }
}

Component({
  properties: {
    activekey: {
      type: String,
      value: ''
    },
    canprev: {
      type: Number,
      value: 0
    },
    cannext: {
      type: Number,
      value: 0
    },
    gap: {
      type: Number,
      value: 32
    },
    refresh: {
      type: Number,
      value: 0
    }
  },

  data: {
    stepPx: getInitialStepPx(32),
    resetSeq: 0
  },

  lifetimes: {
    attached: function () {
      this._measured = false
      this._measureTimer = null
      this._safetyTimer = null
    },
    ready: function () {
      var self = this
      this.measureStage()
      this._measureTimer = setTimeout(function () {
        self.measureStage()
      }, 220)
    },
    detached: function () {
      if (this._measureTimer) {
        clearTimeout(this._measureTimer)
        this._measureTimer = null
      }
      if (this._safetyTimer) {
        clearTimeout(this._safetyTimer)
        this._safetyTimer = null
      }
    }
  },

  observers: {
    activekey: function () {
      if (this._safetyTimer) {
        clearTimeout(this._safetyTimer)
        this._safetyTimer = null
      }
    },
    refresh: function () {
      var self = this
      if (typeof wx.nextTick === 'function') {
        wx.nextTick(function () {
          self.measureStage()
        })
      } else {
        this.measureStage()
      }
    }
  },

  methods: {
    measureStage: function () {
      var self = this
      var gapPx = typeof this.properties.gap === 'number' && this.properties.gap >= 0 ? this.properties.gap : 32
      this.createSelectorQuery()
        .select('#dcp-stage')
        .boundingClientRect()
        .exec(function (res) {
          var rect = res && res[0]
          if (!rect || !(rect.width > 0)) return
          var nextStep = Math.round((rect.width + gapPx) * 100) / 100
          self._measured = true
          if (Math.abs(nextStep - (self.data.stepPx || 0)) > 0.5) {
            self.setData({ stepPx: nextStep })
          }
        })
    },

    onWxsEnsureMeasured: function () {
      if (!this._measured) {
        this.measureStage()
      }
    },

    onWxsPreview: function (payload) {
      var dir = payload && payload.dir < 0 ? -1 : 1
      this.triggerEvent('preview', { dir: dir })
    },

    onWxsCommit: function (payload) {
      var self = this
      var dir = payload && payload.dir < 0 ? -1 : 1
      if (this._safetyTimer) {
        clearTimeout(this._safetyTimer)
        this._safetyTimer = null
      }
      this.triggerEvent('commit', { dir: dir })
      // Defensive fallback: if parent did not update activekey within 380ms, reset track to 0
      this._safetyTimer = setTimeout(function () {
        self._safetyTimer = null
        self.setData({ resetSeq: (self.data.resetSeq || 0) + 1 })
      }, 380)
    }
  }
})
