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
  },
  tabBar: {
    color: '#7f8b85',
    selectedColor: '#28483d',
    backgroundColor: '#ffffff',
    borderStyle: 'white',
    list: [
      {
        pagePath: 'pages/index/index',
        text: '评估',
        iconPath: 'assets/tabbar/analyze.png',
        selectedIconPath: 'assets/tabbar/analyze-selected.png'
      },
      {
        pagePath: 'pages/examples/index',
        text: '实时地图',
        iconPath: 'assets/tabbar/examples.png',
        selectedIconPath: 'assets/tabbar/examples-selected.png'
      }
    ]
  }
})
