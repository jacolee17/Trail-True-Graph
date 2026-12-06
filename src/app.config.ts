export default defineAppConfig({
  lazyCodeLoading: 'requiredComponents',
  pages: [
    'pages/index/index',
    'pages/examples/index',
    'pages/guide/index',
    'pages/report/index',
    'pages/segment/index',
    'pages/file-upload/index'
  ],
  window: {
    backgroundTextStyle: 'dark',
    navigationBarBackgroundColor: '#f3f5f1',
    navigationBarTitleText: 'Trail Intelligence',
    navigationBarTextStyle: 'black'
  }
})
