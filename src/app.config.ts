export default defineAppConfig({
  pages: [
    'pages/index/index',
    'pages/examples/index',
    'pages/guide/index',
    'pages/analyzing/index',
    'pages/report/index',
    'pages/segment/index'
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
        iconPath: 'assets/tabbar/analyze.svg',
        selectedIconPath: 'assets/tabbar/analyze-selected.svg'
      },
      {
        pagePath: 'pages/examples/index',
        text: '示例',
        iconPath: 'assets/tabbar/examples.svg',
        selectedIconPath: 'assets/tabbar/examples-selected.svg'
      },
      {
        pagePath: 'pages/guide/index',
        text: '须知',
        iconPath: 'assets/tabbar/guide.svg',
        selectedIconPath: 'assets/tabbar/guide-selected.svg'
      }
    ]
  }
})
