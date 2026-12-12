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
    backgroundColor: '#f3f5f1',
    backgroundColorTop: '#f3f5f1',
    backgroundColorBottom: '#f3f5f1',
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
  },
  permission: {
    'scope.userLocation': {
      desc: '用于获取您的实时位置，发现附近户外路线并在地图上叠加通险风险'
    }
  },
  requiredPrivateInfos: ['getLocation', 'startLocationUpdate', 'onLocationChange'],
  supportedMaterials: [
    {
      materialType: 'application/*',
      name: '用${nickname}分析',
      desc: '分析 GPX/KML 徒步轨迹通险风险',
      path: 'pages/index/index'
    }
  ]
})
