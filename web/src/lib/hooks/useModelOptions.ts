import { useMemo } from 'react'
import { selectOptions, useModels, type ModelOption, type OptionFilter } from '../store/models'
import { useSettings } from '../store/settings'

export function useModelOptions(filter: OptionFilter = {}): ModelOption[] {
  const lists = useModels((s) => s.lists)
  const customProviders = useSettings((s) => s.customProviders)
  const providers = useSettings((s) => s.providers)
  const enabled = useSettings((s) => s.models.enabled)
  const kinds = filter.kinds?.join(',')
  return useMemo(
    () => selectOptions(lists, customProviders, providers, enabled, { kinds: kinds ? (kinds.split(',') as OptionFilter['kinds']) : undefined, vision: filter.vision, enabledOnly: filter.enabledOnly }),
    [lists, customProviders, providers, enabled, kinds, filter.vision, filter.enabledOnly],
  )
}
