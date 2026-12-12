import React, { useEffect, useRef } from 'react';
import Taro, { useDidHide, useDidShow, useLaunch } from '@tarojs/taro';
import {
  enqueueForwardMaterial,
  type ForwardMaterialItem
} from '@/services/routeImport';
// 全局样式
import './app.scss';

const CHAT_MATERIAL_SCENE = 1173;

type LaunchLikeOptions = {
  scene?: number;
  forwardMaterials?: ForwardMaterialItem[];
};

const extractForwardMaterial = (
  options?: LaunchLikeOptions,
  allowEnterOptionsFallback = false
): ForwardMaterialItem | null => {
  const fromCallback = options?.forwardMaterials;
  if (Array.isArray(fromCallback) && fromCallback.length > 0 && fromCallback[0]?.path) {
    return fromCallback[0];
  }
  if (!allowEnterOptionsFallback) return null;
  try {
    const enterOpts = Taro.getEnterOptionsSync?.() as LaunchLikeOptions | undefined;
    if (
      enterOpts &&
      (enterOpts.scene === CHAT_MATERIAL_SCENE || Array.isArray(enterOpts.forwardMaterials)) &&
      Array.isArray(enterOpts.forwardMaterials) &&
      enterOpts.forwardMaterials.length > 0 &&
      enterOpts.forwardMaterials[0]?.path
    ) {
      return enterOpts.forwardMaterials[0];
    }
  } catch {
    // H5 或不支持 getEnterOptionsSync 的环境忽略
  }
  return null;
};

const ensureIndexTabVisible = (): void => {
  try {
    const pages = Taro.getCurrentPages?.() || [];
    const top = pages[pages.length - 1];
    const route = String(top?.route || '').replace(/^\//, '');
    if (route && route !== 'pages/index/index') {
      Taro.switchTab({ url: '/pages/index/index', fail: () => {} });
    }
  } catch {
    // 忽略非小程序环境路由切换失败
  }
};

function App(props) {
  const checkedInitialEnterRef = useRef(false);

  const handleEnterOptions = (options?: LaunchLikeOptions, allowFallback = false) => {
    const material = extractForwardMaterial(options, allowFallback);
    if (!material) return;
    const queued = enqueueForwardMaterial(material);
    if (queued) {
      console.info('[App] received chat forwardMaterial', {
        name: material.name,
        type: material.type,
        size: material.size
      });
      ensureIndexTabVisible();
    }
  };

  useEffect(() => {});

  useLaunch((options) => {
    checkedInitialEnterRef.current = true;
    handleEnterOptions(options as LaunchLikeOptions, true);
  });

  // 对应 onShow（热启动从微信聊天素材打开时也会触发）
  useDidShow((options) => {
    const allowFallback = !checkedInitialEnterRef.current;
    checkedInitialEnterRef.current = true;
    handleEnterOptions(options as LaunchLikeOptions, allowFallback);
  });

  // 对应 onHide
  useDidHide(() => {});

  return props.children;
}

export default App;
