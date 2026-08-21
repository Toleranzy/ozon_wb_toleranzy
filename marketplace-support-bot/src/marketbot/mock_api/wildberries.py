from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Header, HTTPException, Response


def create_app() -> FastAPI:
    app = FastAPI(title="Mock Wildberries API", version="0.1.0")
    app.state.question_answers = []
    app.state.feedback_answers = []

    def authorize(token: str | None, *, write: bool = False) -> None:
        expected = "wb-write" if write else "wb-read"
        if token != expected:
            raise HTTPException(status_code=401, detail="invalid token")

    @app.get("/health")
    @app.get("/ping")
    async def health(authorization: str | None = Header(default=None)) -> dict[str, str]:
        if authorization is not None:
            authorize(authorization)
        return {"Status": "OK"}

    @app.get("/api/v1/questions")
    async def questions(
        isAnswered: bool,  # noqa: N803 - official WB parameter spelling
        take: int,
        skip: int,
        authorization: str | None = Header(default=None),
        order: str | None = None,
    ) -> dict[str, Any]:
        authorize(authorization)
        items = [
            {
                "id": "wb-question-1",
                "text": "Подойдёт ли размер для взрослого?",
                "createdDate": "2026-08-20T10:00:00Z",
                "productDetails": {
                    "nmId": 14917842,
                    "productName": "Защитная экипировка",
                    "supplierArticle": "SKU-WB-1",
                },
            }
        ]
        selected = [] if isAnswered or skip else items[:take]
        return {
            "data": {"countUnanswered": len(items), "countArchive": 0, "questions": selected},
            "error": False,
            "errorText": "",
            "additionalErrors": None,
        }

    @app.get("/api/v1/feedbacks")
    async def feedbacks(
        isAnswered: bool,  # noqa: N803 - official WB parameter spelling
        take: int,
        skip: int,
        authorization: str | None = Header(default=None),
        order: str | None = None,
    ) -> dict[str, Any]:
        authorize(authorization)
        items = [
            {
                "id": "wb-feedback-1",
                "text": "Товар хороший",
                "pros": "Удобный",
                "cons": "Коробка помята",
                "productValuation": 4,
                "createdDate": "2026-08-20T10:05:00Z",
                "productDetails": {
                    "nmId": 987654321,
                    "productName": "Спортивный товар",
                    "supplierArticle": "SKU-WB-2",
                },
            }
        ]
        selected = [] if isAnswered or skip else items[:take]
        return {
            "data": {"countUnanswered": len(items), "countArchive": 0, "feedbacks": selected},
            "error": False,
            "errorText": "",
            "additionalErrors": None,
        }

    @app.patch("/api/v1/questions", status_code=200)
    async def answer_question(
        payload: dict[str, Any],
        authorization: str | None = Header(default=None),
    ) -> dict[str, object]:
        authorize(authorization, write=True)
        app.state.question_answers.append(payload)
        return {"data": None, "error": False, "errorText": "", "additionalErrors": None}

    @app.post("/api/v1/feedbacks/answer", status_code=204)
    async def answer_feedback(
        payload: dict[str, Any],
        authorization: str | None = Header(default=None),
    ) -> Response:
        authorize(authorization, write=True)
        app.state.feedback_answers.append(payload)
        return Response(status_code=204)

    return app


app = create_app()
