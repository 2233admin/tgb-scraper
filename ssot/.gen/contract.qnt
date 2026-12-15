// 由 ssot gen 从 contract/*.vdmsl 生成；只读，不要手改。
module Vdm {
  type Opt[a] = | Nil | Some(a)
}
module collector_registry {
  type SourceId = str
  type Zone = | Zone_Proven | Zone_Unproven
  type Registry = { zones: SourceId -> Zone }
  pure val initial: Registry = { zones: Map() }
  type Call =
    | register({ s: SourceId, z: Zone })
    | resolve({ s: SourceId, result: Zone })
}
module collector_store {
  type ArticleId = str
  type Store = { seen: Set[ArticleId] }
  pure val initial: Store = { seen: Set() }
  type Call =
    | ingest({ a: ArticleId })
}
module contract {
  import collector_registry as collector_registry
  import collector_store as collector_store
  type Call =
    | NoCall
    | collector_registry(collector_registry::Call)
    | collector_store(collector_store::Call)
}
