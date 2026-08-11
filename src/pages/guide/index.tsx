import React from 'react'
import { Text, View } from '@tarojs/components'
import styles from './index.module.scss'

const rules = [
  {
    index: '01',
    title: '附近有路线，不等于目标路线有路',
    desc: '必须验证目标轨迹本身是否有连续通过证据。'
  },
  {
    index: '02',
    title: '到达节点，不等于连接段已经验证',
    desc: '山口和营地两端有人到过，中间仍可能是断崖、碎石坡或无路区。'
  },
  {
    index: '03',
    title: '未知不是低风险',
    desc: '缺少轨迹或地形证据时，系统明确标记待核验，不把未知当作安全。'
  }
]

const GuidePage: React.FC = () => (
  <View className={styles.page}>
    <View className={styles.hero}>
      <Text className={styles.eyebrow}>SAFETY FIRST</Text>
      <Text className={styles.title}>风险报告是辅助判断，{'\n'}不是通行许可。</Text>
      <Text className={styles.subtitle}>出发前必须结合实时天气、封路公告、当地向导和个人能力。</Text>
    </View>

    <View className={styles.priorityCard}>
      <Text className={styles.priorityLabel}>风险优先级</Text>
      <Text className={styles.priorityText}>无路且恶劣地形</Text>
      <View className={styles.priorityDivider} />
      <Text className={styles.priorityText}>无路</Text>
      <View className={styles.priorityDivider} />
      <Text className={styles.priorityText}>有路但很累</Text>
    </View>

    <View className={styles.rules}>
      {rules.map((rule) => (
        <View key={rule.index} className={styles.rule}>
          <Text className={styles.ruleIndex}>{rule.index}</Text>
          <View className={styles.ruleBody}>
            <Text className={styles.ruleTitle}>{rule.title}</Text>
            <Text className={styles.ruleDesc}>{rule.desc}</Text>
          </View>
        </View>
      ))}
    </View>

    <View className={styles.dataCard}>
      <Text className={styles.dataTitle}>数据状态怎么读</Text>
      <View className={styles.dataRow}>
        <Text className={styles.availableTag}>可用</Text>
        <Text className={styles.dataText}>来自导入文件的真实计算，或已接入的证据源。</Text>
      </View>
      <View className={styles.dataRow}>
        <Text className={styles.sampleTag}>示例</Text>
        <Text className={styles.dataText}>只用于展示产品能力，不能用于实际出行决策。</Text>
      </View>
      <View className={styles.dataRow}>
        <Text className={styles.unknownTag}>未知</Text>
        <Text className={styles.dataText}>数据缺失或未接入，需要人工补充核验。</Text>
      </View>
    </View>

    <View className={styles.disclaimer}>
      <Text className={styles.disclaimerTitle}>重要声明</Text>
      <Text className={styles.disclaimerText}>
        本工具不能替代当地向导、实时天气、封路公告和个人现场决策。高海拔、无人区和技术地形应优先采用保守方案。
      </Text>
    </View>
  </View>
)

export default GuidePage
