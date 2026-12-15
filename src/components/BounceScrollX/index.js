function getDefaultViewportWidth() {
  try {
    var info =
      typeof wx.getWindowInfo === 'function' ? wx.getWindowInfo() : wx.getSystemInfoSync()
    if (info && info.windowWidth > 0) return info.windowWidth
  } catch (e) {
    // ignore
  }
  return 375
}

Component({
  properties: {
    scrollleft: {
      type: Number,
      value: 0
    },
    scrollanim: {
      type: Number,
      value: 0
    },
    scrollseq: {
      type: Number,
      value: 0
    },
    measurekey: {
      type: String,
      value: ''
    }
  },

  data: {
    syncState: {
      containerWidth: getDefaultViewportWidth(),
      maxScroll: 0,
      scrollLeft: 0,
      animate: false,
      cmdSeq: 0
    }
  },

  lifetimes: {
    created: function () {
      this._cmdSeq = 0
      this._lastScrollSeq = -1
      this._containerWidth = getDefaultViewportWidth()
      this._maxScroll = 0
      this._measured = false
      this._timers = []
      this._lastRefreshAt = 0
      this._isAttached = false
    },
    attached: function () {
      this._isAttached = true
      if (!Array.isArray(this._timers)) {
        this._timers = []
      }
    },
    ready: function () {
      this.scheduleMeasurements()
    },
    detached: function () {
      this._isAttached = false
      this.clearTimers()
    }
  },

  observers: {
    'scrollleft, scrollanim, scrollseq': function (scrollleft, scrollanim, scrollseq) {
      if (scrollseq === this._lastScrollSeq) return
      this._lastScrollSeq = scrollseq
      this._cmdSeq = (this._cmdSeq || 0) + 1
      var targetLeft = typeof scrollleft === 'number' && scrollleft > 0 ? scrollleft : 0
      this.setData({
        syncState: {
          containerWidth: this._containerWidth || 375,
          maxScroll: this._maxScroll || 0,
          scrollLeft: targetLeft,
          animate: !!scrollanim,
          cmdSeq: this._cmdSeq
        }
      })
      if (this._isAttached && !this._measured) {
        this.measureBounds()
      }
    },
    measurekey: function () {
      if (!this._isAttached) return
      this.scheduleMeasurements()
    }
  },

  methods: {
    clearTimers: function () {
      if (!Array.isArray(this._timers)) {
        this._timers = []
        return
      }
      for (var i = 0; i < this._timers.length; i += 1) {
        clearTimeout(this._timers[i])
      }
      this._timers = []
    },

    scheduleMeasurements: function () {
      var self = this
      this.clearTimers()
      if (!this._isAttached) return
      var delays = [24, 160, 420]
      for (var i = 0; i < delays.length; i += 1) {
        ;(function (d) {
          var t = setTimeout(function () {
            if (!self._isAttached) return
            self.measureBounds()
          }, d)
          self._timers.push(t)
        })(delays[i])
      }
    },

    measureBounds: function () {
      var self = this
      if (!this._isAttached) return
      var query = this.createSelectorQuery()
      query.select('#bsx-vp').boundingClientRect()
      query.select('#bsx-track').boundingClientRect()
      query.exec(function (res) {
        if (!self._isAttached) return
        var vpRect = res && res[0]
        var trRect = res && res[1]
        var cw = vpRect && vpRect.width > 0 ? vpRect.width : 0
        var tw = trRect && trRect.width > 0 ? trRect.width : 0
        if (cw <= 0 || tw <= 0) return

        var nextMax = Math.max(0, Math.ceil(tw - cw))
        var changed =
          !self._measured ||
          Math.abs(cw - (self._containerWidth || 0)) > 0.5 ||
          Math.abs(nextMax - (self._maxScroll || 0)) > 0.5
        self._measured = true
        self._containerWidth = cw
        self._maxScroll = nextMax

        if (changed) {
          // Keep cmdSeq unchanged so WXS preserves live scroll position while updating bounds
          self.setData({
            syncState: {
              containerWidth: cw,
              maxScroll: nextMax,
              scrollLeft: self.data.syncState.scrollLeft,
              animate: false,
              cmdSeq: self._cmdSeq || 0
            }
          })
        }
      })
    },

    onWxsEnsureBounds: function () {
      var now = Date.now()
      if (this._measured && now - (this._lastRefreshAt || 0) < 800) return
      this._lastRefreshAt = now
      this.measureBounds()
    },

    onWxsInteract: function (payload) {
      var interacting = !!(payload && payload.interacting)
      this.triggerEvent('interact', { interacting: interacting })
    },

    onWxsMoveCancel: function () {
      this.triggerEvent('movecancel')
    }
  }
})
