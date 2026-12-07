from cb_nlp.normalize import translate_ollama as to


def test_prompt_lists_only_terms_in_the_sentence():
    p = to.prompt("La inflación subyacente bajó y la holgura aumentó.")
    assert p.startswith("Reference the following translations:\n")
    assert "inflación subyacente translates to core inflation" in p
    assert "holgura translates to slack" in p
    assert "no subyacente" not in p and "output gap" not in p
    assert p.endswith("\n\nLa inflación subyacente bajó y la holgura aumentó.")


def test_prompt_without_terms_has_no_reference_block():
    assert to.prompt("El empleo aumentó.").startswith("Translate the following text into English")


def test_translator_sends_small_context_and_reports_cut_output(monkeypatch):
    sent = []

    def fake_get(self, path, body=None):
        if path == "/api/tags":
            return {"models": [{"name": to.DEFAULT_MODEL, "digest": "abc"}]}
        sent.append(body)
        cut = "largo" in body["messages"][0]["content"]
        return {
            "message": {"content": " Employment\nrose. "},
            "done_reason": "length" if cut else "stop",
        }

    monkeypatch.setattr(to.OllamaTranslator, "_get", fake_get)
    tr = to.OllamaTranslator()
    assert tr.revision == "abc"
    assert tr.translate(["El empleo aumentó.", "Texto largo."]) == [
        ("Employment rose.", True), ("Employment rose.", False),
    ]  # fmt: skip
    assert sent[0]["options"]["num_ctx"] == to.NUM_CTX and sent[0]["stream"] is False


def test_model_is_unloaded_every_so_many_requests(monkeypatch):
    paths = []

    def fake_get(self, path, body=None):
        paths.append((path, (body or {}).get("keep_alive")))
        if path == "/api/tags":
            return {"models": [{"name": to.DEFAULT_MODEL, "digest": "abc"}]}
        return {"message": {"content": "x"}, "done_reason": "stop"}

    monkeypatch.setattr(to.OllamaTranslator, "_get", fake_get)
    monkeypatch.setattr(to, "UNLOAD_EVERY", 2)
    to.OllamaTranslator().translate(["a", "b", "c"])
    assert paths.count(("/api/generate", 0)) == 1 and paths[3] == ("/api/generate", 0)


def test_stance_hint_is_for_monetary_policy_only():
    assert "monetary policy stance" in to.prompt("La postura actual es apropiada.")
    for spanish in (
        "Una postura fiscal sólida es esencial.",
        "La postura proteccionista de Estados Unidos se intensificó.",
        "Hay incertidumbre sobre la postura de Estados Unidos en materia comercial.",
    ):
        assert "monetary policy stance" not in to.prompt(spanish)


def test_risk_list_items_get_a_direction_hint():
    assert "Al alza translates to On the upside" in to.prompt("Al alza, que el peso se deprecie.")
    assert "On the downside" in to.prompt("A la baja, que la actividad sea menor a la prevista.")
    assert "upside risks" in to.prompt("Entre los riesgos al alza, la mayoría mencionó el peso.")
    assert "upside" not in to.prompt("Las tasas se ajustaron al alza durante el periodo.")


def test_stance_hint_is_dropped_in_a_sentence_about_fiscal_policy():
    fiscal = "En cuanto a la política fiscal, una postura sólida es esencial."
    assert "monetary policy stance" not in to.prompt(fiscal)
    both = "La política fiscal y la postura monetaria deben apoyarse."
    assert "monetary policy stance" in to.prompt(both)
