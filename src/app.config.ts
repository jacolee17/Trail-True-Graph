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
    navigationBarBackgroundColor: '#f4f0e6',
    navigationBarTitleText: 'Trail Intelligence',
    navigationBarTextStyle: 'black'
  },
  tabBar: {
    color: '#626a64',
    selectedColor: '#173e32',
    backgroundColor: '#f4f0e6',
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
        text: '示例',
        iconPath: 'assets/tabbar/examples.png',
        selectedIconPath: 'assets/tabbar/examples-selected.png'
      },
      {
        pagePath: 'pages/guide/index',
        text: '须知',
        iconPath: 'assets/tabbar/guide.png',
        selectedIconPath: 'assets/tabbar/guide-selected.png'
      }
    ]
  }
})
