import ast
import json
from pathlib import Path

from test_api import ROOT, client, module


def original_literal_rules():
    tree = ast.parse((ROOT / "app.py").read_text())
    declaration = next(node for node in tree.body if isinstance(node, ast.Assign)
                       and any(isinstance(target, ast.Name) and target.id == "MODEL_RULES"
                               for target in node.targets))
    return ast.literal_eval(declaration.value)


def described_models():
    # The catalogue index contains metadata; descriptions are loaded by label.
    return [client.get('/api/rules',params={'label':row['label']}).json()['model']
            for row in client.get('/api/rules').json()['models']]


def test_rules_preserve_original_words_and_all_catalogue_implementations():
    from haa.model_catalog import MODEL_CATALOG

    response = client.get("/api/rules")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["source"] == "app.py:MODEL_RULES"
    assert [row["label"] for row in body["models"]] == [item.label for item in MODEL_CATALOG]
    by_label = {row["label"]: row for row in described_models()}
    for label, text in original_literal_rules().items():
        assert by_label[label]["markdown"] == text
    for item in MODEL_CATALOG:
        assert by_label[item.label]["risk_warning"] == getattr(item.model_class, "risk_warning", None)
    assert "**13612U:**" in client.get('/api/rules',params={'label':'Momentum-Correlation Triplet'}).json()["implementation_notes"]


def test_generated_tase_rules_are_preserved_and_technical_descriptions_are_complete():
    rows = {row["label"]: row for row in described_models()}
    assert "50% 1187079 / 50% 1149038" in rows["A-RVol Shifter V3 Cash-Only Israel"]["markdown"]
    for label, row in rows.items():
        if label.startswith("A-RVol V3 US Signals / TASE"):
            assert row["markdown"].startswith(rows["A-RVol Shifter V3 Cash-Only"]["markdown"])
            assert row["risk_warning"] in row["markdown"]
    missing = {row["label"] for row in rows.values() if row["description_missing"]}
    assert missing == set()
    assert all(row['markdown'].strip() for row in rows.values())


def test_rules_need_no_live_market_data_or_streamlit_execution(monkeypatch):
    from haa import data, tase_data
    def forbidden(*args, **kwargs):
        raise AssertionError("Rules must not fetch market data")
    monkeypatch.setattr(data, "download_yahoo_prices", forbidden)
    monkeypatch.setattr(data, "download_yahoo_daily_bars", forbidden)
    monkeypatch.setattr(tase_data, "TasePriceSource", forbidden)
    module._shared_rules.cache_clear()
    assert client.get("/api/rules").status_code == 200


def test_rule_source_failure_is_visible(monkeypatch):
    def failed():
        raise ValueError("Shared rule source is missing")
    monkeypatch.setattr(module, "_shared_rules", failed)
    response = client.get("/api/rules")
    assert response.status_code == 500
    assert response.json()["detail"] == "ValueError: Shared rule source is missing"


def test_deployment_bundles_source_and_navigation_names_the_catalogue():
    assert "/app.py" not in (ROOT / ".vercelignore").read_text().splitlines()
    source = (ROOT / "web" / "components" / "top-navigation.tsx").read_text()
    navigation_text = json.loads((ROOT / 'web/content/navigation.json').read_text())
    tree = ast.parse((ROOT / "app.py").read_text())
    navigation = next(node for node in ast.walk(tree) if isinstance(node, ast.Call)
                      and isinstance(node.func, ast.Attribute) and node.func.attr == "radio"
                      and node.args and isinstance(node.args[0], ast.Constant)
                      and node.args[0].value == "Primary navigation")
    for name in ast.literal_eval(navigation.args[1]):
        name = "Strategy Catalogue" if name == "Rules" else name
        assert name in {page['label'] for page in navigation_text['pages']}
    assert 'aria-disabled="true"' not in source
    assert 'from "../content/navigation.json"' in source
    assert 'navigation.pages.map' in source
    assert navigation_text['brand']=='Signalboard'
    assert '<div className="brand">{navigation.brand} <TestLoginBadge /></div>' in source


def test_plain_rules_match_supplied_text_without_changing_technical_fields():
    supplied = json.loads((ROOT / "data" / "strategy_plain_language.json").read_text())["strategies"]
    for row in described_models():
        expected = supplied.get(row["label"], {})
        assert row["plain_text"] == expected.get("plain_language")
        assert row["plain_flags"] == expected.get("flags", [])


def test_missing_plain_label_is_safe(monkeypatch):
    monkeypatch.setattr(module, "_plain_rules", lambda: {})
    rows = described_models()
    assert rows
    assert all(row["plain_text"] is None and row["plain_flags"] == [] for row in rows)


def test_every_catalogue_entry_has_both_texts_with_matching_identity_and_currency():
    from haa.model_catalog import MODEL_CATALOG
    supplied=json.loads((ROOT/'data/strategy_plain_language.json').read_text())
    rows={row['label']:row for row in described_models()}
    assert set(rows)=={item.label for item in MODEL_CATALOG}==set(supplied['strategies'])
    for item in MODEL_CATALOG:
        plain=supplied['strategies'][item.label]
        assert plain['label']==item.label
        assert plain['execution_currency']==item.execution_currency
        assert plain['plain_language'].strip()
        assert rows[item.label]['plain_text']==plain['plain_language']
        assert rows[item.label]['markdown'].strip()
        assert rows[item.label]['description_missing'] is False
        assert set(plain['flags'])<=set(supplied['flag_notes'])


def test_triplet_technical_text_documents_the_actual_selection_and_fallback_rules():
    text=client.get('/api/rules',params={'label':'Momentum-Correlation Triplet'}).json()['model']['markdown']
    for detail in ['3-, 6- and 12-month','strictly greater than BIL', 'highest-ranked five',
                   '252 daily simple-return', 'Pearson correlations', 'one-third',
                   'no triplet has 252 common observations', 'top three momentum qualifiers',
                   'no qualifiers, hold 100% BIL', 'next available trading-session close']:
        assert detail in text


def test_plain_file_is_read_once(monkeypatch):
    module._plain_rules.cache_clear()
    original = Path.read_text
    reads = []
    def counted(path, *args, **kwargs):
        if path.name == "strategy_plain_language.json":
            reads.append(path)
        return original(path, *args, **kwargs)
    monkeypatch.setattr(Path, "read_text", counted)
    try:
        assert client.get("/api/rules").status_code == 200
        assert client.get("/api/rules").status_code == 200
        assert len(reads) == 1
    finally:
        module._plain_rules.cache_clear()
