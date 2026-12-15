/// <reference types="@tarojs/taro" />

declare module '*.png';
declare module '*.gif';
declare module '*.jpg';
declare module '*.jpeg';
declare module '*.svg';
declare module '*.css';
declare module '*.less';
declare module '*.scss';
declare module '*.sass';
declare module '*.styl';

declare namespace NodeJS {
  interface ProcessEnv {
    /** NODE 内置环境变量, 会影响到最终构建生成产物 */
    NODE_ENV: 'development' | 'production',
    /** 当前构建的平台 */
    TARO_ENV: 'weapp' | 'swan' | 'alipay' | 'h5' | 'rn' | 'tt' | 'quickapp' | 'qq' | 'jd'
    /**
     * 当前构建的小程序 appid
     * @description 若不同环境有不同的小程序，可通过在 env 文件中配置环境变量`TARO_APP_ID`来方便快速切换 appid， 而不必手动去修改 dist/project.config.json 文件
     * @see https://taro-docs.jd.com/docs/next/env-mode-config#特殊环境变量-taro_app_id
     */
    TARO_APP_ID: string
  }
}

declare namespace JSX {
  interface IntrinsicElements {
    'profile-sync-scroller': {
      trackwidth: number
      minisvg: string
      focusx: number
      focusseq: number
      revealleft?: number
      revealright?: number
      revealdir?: number
      revealseq?: number
      refresh: number
      onMetrics?: (event: { detail?: { viewportWidth?: number; minimapWidth?: number } }) => void
      children?: unknown
    }
    'bounce-scroll-x': {
      scrollleft?: number
      scrollanim?: number
      scrollseq?: number
      measurekey?: string
      onInteract?: (event: { detail?: { interacting?: boolean } }) => void
      onMovecancel?: () => void
      children?: unknown
    }
    'detail-card-pager': {
      activekey: string
      canprev: number
      cannext: number
      gap?: number
      refresh?: number
      onPreview?: (event: { detail?: { dir?: number } }) => void
      onCommit?: (event: { detail?: { dir?: number } }) => void
      children?: unknown
    }
  }
}
