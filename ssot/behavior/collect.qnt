// 登记源、采集落盘的次序（账本状态用生成的契约状态）。
module collect {
  import contract.* from "../.gen/contract"
  import collector_registry as R from "../.gen/contract"
  import collector_store as S from "../.gen/contract"

  pure val SOURCES = Set("s1", "s2")
  pure val ARTICLES = Set("a1", "a2")

  var lastCall: Call
  var reg: R::Registry
  var lib: S::Store

  action init = all {
    lastCall' = NoCall,
    reg' = R::initial,
    lib' = S::initial,
  }

  action doRegister(s: str): bool = all {
    not(s.in(reg.zones.keys())),
    lastCall' = collector_registry(R::register({ s: s, z: R::Zone_Proven })),
    reg' = { ...reg, zones: reg.zones.put(s, R::Zone_Proven) },
    lib' = lib,
  }

  // REQ-2
  action doIngest(a: str): bool = all {
    not(a.in(lib.seen)),
    lastCall' = collector_store(S::ingest({ a: a })),
    lib' = { ...lib, seen: lib.seen.union(Set(a)) },
    reg' = reg,
  }

  // 采集运行器
  pure val participant_runner = Set("doRegister", "doIngest")

  action step = {
    nondet s = SOURCES.oneOf()
    nondet a = ARTICLES.oneOf()
    any { doRegister(s), doIngest(a) }
  }

  val safety = lib.seen.subseteq(ARTICLES)

  // 覆盖目标：两篇文章都已落盘。
  val witnessAllSeen = lib.seen.size() == 2
}
