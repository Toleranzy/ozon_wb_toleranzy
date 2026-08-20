from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Header, HTTPException

SCOPED_KEYS = {
    "question_read": "question-read",
    "review_read": "review-read",
    "product_read": "product-read",
    "question_write": "question-write",
    "review_write": "review-write",
}


def create_app() -> FastAPI:
    app = FastAPI(title="Ozon Seller API mock")
    app.state.question_answers = []
    app.state.review_comments = []

    def authorize(scope: str, client_id: str | None, api_key: str | None) -> None:
        if client_id != "mock-client":
            raise HTTPException(status_code=401, detail="invalid client")
        if api_key != SCOPED_KEYS[scope]:
            raise HTTPException(status_code=403, detail="scope denied")

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/v1/question/list")
    async def questions(
        payload: dict[str, Any],
        client_id: str | None = Header(default=None, alias="Client-Id"),
        api_key: str | None = Header(default=None, alias="Api-Key"),
    ) -> dict[str, Any]:
        authorize("question_read", client_id, api_key)
        limit = int(payload.get("limit", 100))
        if payload.get("last_id"):
            return {"questions": [], "last_id": ""}
        return {
            "questions": [
                {
                    "id": "ozon-question-1",
                    "text": "Подойдет ли размер для взрослого?",
                    "sku": 100001,
                    "status": "NEW",
                }
            ][:limit],
            "last_id": "question-next",
        }

    @app.post("/v2/review/list")
    async def reviews(
        payload: dict[str, Any],
        client_id: str | None = Header(default=None, alias="Client-Id"),
        api_key: str | None = Header(default=None, alias="Api-Key"),
    ) -> dict[str, Any]:
        authorize("review_read", client_id, api_key)
        limit = int(payload.get("limit", 100))
        if payload.get("last_id"):
            return {"result": {"reviews": [], "last_id": ""}}
        return {
            "result": {
                "reviews": [
                    {
                        "id": "ozon-review-1",
                        "text": "Товар хороший, но коробка помята",
                        "rating": 4,
                        "sku": 100001,
                    }
                ][:limit],
                "last_id": "review-next",
            }
        }

    @app.post("/v3/product/list")
    async def products(
        payload: dict[str, Any],
        client_id: str | None = Header(default=None, alias="Client-Id"),
        api_key: str | None = Header(default=None, alias="Api-Key"),
    ) -> dict[str, Any]:
        authorize("product_read", client_id, api_key)
        limit = int(payload.get("limit", 100))
        if payload.get("last_id"):
            return {"result": {"items": [], "last_id": "", "total": 1}}
        return {
            "result": {
                "items": [{"product_id": 501, "offer_id": "SKU-501"}][:limit],
                "last_id": "product-next",
                "total": 1,
            }
        }

    @app.post("/v1/question/answer/create")
    async def answer_question(
        payload: dict[str, Any],
        client_id: str | None = Header(default=None, alias="Client-Id"),
        api_key: str | None = Header(default=None, alias="Api-Key"),
    ) -> dict[str, Any]:
        authorize("question_write", client_id, api_key)
        app.state.question_answers.append(payload)
        return {"result": {"answer_id": f"answer-{len(app.state.question_answers)}"}}

    @app.post("/v1/review/comment/create")
    async def comment_review(
        payload: dict[str, Any],
        client_id: str | None = Header(default=None, alias="Client-Id"),
        api_key: str | None = Header(default=None, alias="Api-Key"),
    ) -> dict[str, Any]:
        authorize("review_write", client_id, api_key)
        app.state.review_comments.append(payload)
        return {"result": {"comment_id": f"comment-{len(app.state.review_comments)}"}}

    return app


app = create_app()
