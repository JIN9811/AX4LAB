import json
from types import SimpleNamespace

import httpx
import pytest

from app.chat_evidence import local_evidence
from knowledge import chat_research as research


@pytest.fixture
def wire(monkeypatch):
    for name in ("TAVILY_API_KEY", "SERPER_API_KEY", "OPENALEX_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    calls, replies = [], {}
    def handle(request):
        calls.append(request)
        return replies.get(request.url.host, httpx.Response(503))
    real = httpx.AsyncClient
    monkeypatch.setattr(research, "client", lambda: real(transport=httpx.MockTransport(handle)))
    return calls, replies


@pytest.mark.asyncio
async def test_public_sources_and_identifier_checks(wire):
    calls, replies = wire
    replies["api.crossref.org"] = httpx.Response(200, json={"message":{"items":[
        {"title":["Cell design"], "DOI":"10.1000/XYZ", "issued":{"date-parts":[[2025]]},
         "abstract":"<jats:p>Testing</jats:p>", "URL":"http://localhost/private"}]}})
    rows = (await research.search_public("papers", "gyroid"))["items"]
    assert rows[0]["url"] == "https://doi.org/10.1000/xyz"
    assert rows[0]["year"] == "2025" and rows[0]["snippet"] == "Testing"
    assert calls[0].url.params["query.bibliographic"] == "gyroid"
    replies["api.crossref.org"] = httpx.Response(200, json={"message":{"DOI":"10.1000/other","title":["Oops"]}})
    assert not (await research.search_public("doi", "10.1000/xyz"))["items"]
    replies["arxiv.org"] = httpx.Response(302, headers={"location":"http://localhost/"})
    assert not (await research.search_public("read_paper", "2301.12345"))["items"]
    for page in ["<p>Not found</p>", '<article class="ltx_document"><p>wrong</p></article>',
                 '<a href="/abs/2301.44444"></a><article class="ltx_document"><p>Other.</p></article>']:
        replies["arxiv.org"] = httpx.Response(200, text="<title>Paper</title>" + page)
        assert not (await research.search_public("read_paper", "2301.12345"))["items"]
    replies["arxiv.org"] = httpx.Response(200, text='<title>A paper</title><a href="/abs/2301.12345v2">abs</a>'
        '<article class="ltx_document"><script>hidden</script><p>One result.</p></article><p>footer</p>')
    paper = (await research.search_public("read_paper", "2301.12345"))["items"][0]
    assert paper["snippet"] == "One result." and paper["level"] == "excerpt"
    assert all(req.url.host not in {"localhost","127.0.0.1"} for req in calls)


@pytest.mark.asyncio
async def test_other_providers_and_denials(wire, monkeypatch):
    calls, replies = wire
    assert (await research.search_public("web", "polymers"))["status"] == "unavailable"
    for kind, value in (("read_paper","https://foo"), ("doi","../../etc"), ("web","192.168.0.1"),
                        ("web","api_key=hidden"), ("execute","start"), ("papers","a"*301)):
        assert not (await research.search_public(kind, value))["items"]
    assert not calls
    monkeypatch.setenv("SERPER_API_KEY", "fixture")
    replies["google.serper.dev"] = httpx.Response(200, json={"organic":[{"title":"Bad","link":"javascript:test"},
        {"title":"A", "link":"https://example.org/a", "snippet":"A test"}]})
    items = (await research.search_public("web","polymers"))["items"]
    assert [r["title"] for r in items] == ["A"]
    assert json.loads(calls[-1].content)["q"] == "polymers"
    replies["api.openalex.org"] = httpx.Response(200, json={"results":[{"display_name":"Test",
        "doi":"https://doi.org/10.1000/test", "publication_year":2023}]})
    assert (await research.search_public("papers","lattices"))["items"][0]["doi"] == "10.1000/test"


def test_search_policy_is_not_model_permission():
    gate = research.search_policy
    assert gate("Find papers on gyroid", "papers", "gyroid") == "auto"
    assert gate("자이로이드 최신 논문 찾아줘", "papers", "자이로이드") == "auto"
    assert gate("우리 7번 실험이랑 gyroid 논문 비교해", "papers", "gyroid") == "review"
    assert gate("Find papers on gyroid", "papers", "privateXYZ") == "review"
    assert gate("Thanks!", "papers", "gyroid") == "deny"
    assert gate("우리 프린터 상태 알려줘", "web", "printer") == "deny"
    assert gate("What's the latest about TPU?", "web", "TPU") == "auto"


def test_bilingual_public_terms_never_expand_ambiguous_acronyms():
    terms = research.public_terms
    assert terms("TPU 논문 찾아줘", "papers", "Tensor Processing Unit TPU") == "TPU"
    assert terms("자이로이드 논문 찾아줘", "papers", "gyroid") == "gyroid"
    assert research.search_policy("자이로이드 논문 찾아줘","papers","gyroid") == "auto"
    assert terms("Compare our run with papers on gyroid lattices.", "papers", "") == "gyroid lattices"
    assert terms("우리 런이랑 자이로이드 논문 비교해줘", "papers", "") == "gyroid"
    assert terms("Find papers about TPU", "papers", "privateXYZ") == "TPU"
    assert research.search_policy("Search about our private sample", "web", "sample") != "auto"
    assert research.search_policy("Don't search for papers", "papers", "papers") == "deny"
    assert research.search_policy("우리 연구실의 최근 장비 상태?", "web", "장비") != "auto"


@pytest.mark.parametrize("message,expected", [
    ("Find papers on TPU. Sample A17 measured at 53.2 MPa.", "review"),
    ("Please compare results from the current run with papers on TPU", "review"),
    ("Search TPU sample 22.", "review"),
    ("Find papers on TPU and compare to 17 MPa", "review"),
    ("우리 시료 압축강도 3.1MPa랑 TPU 논문 비교해", "review"),
    ("Thanks for the papers on TPU!", "deny"),
    ("TPU 논문 고마워", "deny"),
    ("Don't look up TPU papers", "deny"),
    ("TPU 논문은 검색하지마", "deny"),
    ("Find papers on TPU.", "auto"),
])
def test_no_unreviewed_experiment_data_or_repeat_search(message, expected):
    terms = research.public_terms(message, "papers", "TPU")
    assert terms == "TPU"
    assert research.search_policy(message, "papers", terms) == expected


def test_analysis_bo_and_issues_are_scoped(tmp_path):
    state = SimpleNamespace(run_id="now", stage="bo", loop_count=1, latest_analysis={"objective_score":0.52,
        "loop_id":1}, run_metadata={"bo_agent":{"recommendation":{"candidate_id":"candidate-2"}}},
        agent_status={"design":{"success":False,"loop_id":0},"bo":{"state":"ready","loop_id":1}})
    owner = SimpleNamespace(_state=state, _deps=SimpleNamespace(run_root=tmp_path))
    assert "candidate-2" in str(local_evidence(owner, "agents", "",agent="bo"))
    assert "0.52" in str(local_evidence(owner, "run", ""))
    assert not local_evidence(owner, "issues","")["items"]
    state.latest_analysis["run_id"] = "other"
    state.run_metadata["analysis_report"] = {"run_id":"now","loop_index":1,"objective_score":1.27}
    state.run_metadata["bo_agent"]["loop_index"] = 0
    result = str(local_evidence(owner, "run", ""))
    assert "1.27" in result and "0.52" not in result and "candidate-2" not in result


def test_local_snapshot_scoped_and_bounded(tmp_path):
    owner = SimpleNamespace(_state=SimpleNamespace(run_id="current", stage="analysis", loop_count=0,
        experiment_evaluations=[{"run_id":"other","objective_score":999}, {"objective_score":0,
        "specimen_id":"A","objective":{"unit":"J/g"}, "api_key":"secret"}], device_health={"arm":"offline"}),
        _deps=SimpleNamespace(run_root=tmp_path))
    data = local_evidence(owner,"run","")
    assert data["items"] and "0" in data["items"][-1]["snippet"]
    assert "J/g" in str(data) and "999" not in str(data) and "secret" not in str(data)
    assert not local_evidence(owner,"run","",run_id="../bad")["items"]
    assert "offline" in str(local_evidence(owner, "telemetry", ""))
    review = tmp_path / "previous" / "review"
    review.mkdir(parents=True)
    (review / "index.json").write_text(json.dumps({"run_id":"previous","points":[
        {"id":"000001","stage":"analysis","cycle":0},{"id":"000002","stage":"design","cycle":1}]}))
    (review / "000001.json").write_text(json.dumps({"run_id":"previous","cycle":0,
        "state":{"experiment_evaluations":[{"objective_score":12.25}]}}))
    historic = local_evidence(owner,"run","",run_id="previous",cycle=1)
    assert "12.25" in str(historic) and "design" not in str(historic)
    assert not local_evidence(owner,"run","",run_id="previous",cycle=3)["items"]
    assert not local_evidence(owner, "execute", "")["items"]
