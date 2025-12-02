from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field
from pydantic_settings import (
    BaseSettings,
    SettingsConfigDict,
)  # Importação para carregar o .env
import httpx
import uuid
from typing import Optional

# --- Configuração de Ambiente (Pydantic Settings) ---


class Settings(BaseSettings):
    """Carrega as variáveis de ambiente do arquivo .env."""

    # Configurações do Pydantic Settings para carregar do .env
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    blip_base_url: str

    # Define as chaves que serão carregadas do .env
    routermktb2bfb: str
    b2cinsidesales: str


# Instancia o objeto Settings. Ele carrega as variáveis do .env
settings = Settings()

# --- Definição do FastAPI e Mapeamento de Tokens ---

app = FastAPI(
    title="API de Disparo e Redirecionamento BLiP",
    description="Endpoint único para enviar Template e redirecionar para Subbot.",
)

# Constante de URL base
BLIP_BASE_URL = settings.blip_base_url

# Mapeamento de Roteadores para Tokens. Use letras minúsculas.
ROUTER_TOKENS_MAP = {
    "routermktb2bfb": settings.routermktb2bfb,
    "b2cinsidesales": "Key YjJjaW5zaWRlc2FsZXM6Zk9FVDgxUTlOV1VIaVZGVWc3ZUM=",
    # Adicione mais roteadores conforme necessário
}

# --- Modelo de Dados para a Requisição (Pydantic) ---


class BlipRedirecionamento(BaseModel):
    """Modelo de dados para a requisição de disparo e redirecionamento."""

    # NOVO CAMPO: Para selecionar qual token do .env será usado
    router: str = Field(
        ...,
        example="b2c",
        description="Identificador do roteador a ser usado (ex: b2c, b2b).",
    )

    # O número de telefone do destinatário (apenas números, sem código do país, ex: 5511987334981)
    to_phone_number: str = Field(
        ...,
        example="5511987334981",
        description="Número de telefone do destinatário (apenas números).",
    )

    # ID do Bot de Destino (Bot 2), ex: fretrebrascontatoativois@msging.net
    resource_bot_2_id: str = Field(
        ...,
        example="fretrebrascontatoativois@msging.net",
        description="ID do Bot 2 para onde o contato será redirecionado.",
    )

    # ID do Flow no URI (obtido do Builder), ex: c7c50070-ca17-4a5b-83c4-71832a61b143
    flow_id: str = Field(
        ...,
        example="c7c50070-ca17-4a5b-83c4-71832a61b143",
        description="ID do Fluxo (Flow) do Bot 2 (URI).",
    )

    # Nome do Bloco para onde o usuário será enviado, ex: onboarding
    block_id: str = Field(
        ...,
        example="onboarding",
        description="ID do Bloco/Estado para onde o contato será enviado dentro do Bot 2.",
    )

    # Nome do Template a ser disparado, ex: resgate_abandono_2025
    template_name: str = Field(
        ...,
        example="resgate_abandono_2025",
        description="Nome do Template do WhatsApp a ser disparado.",
    )

    # Campos Opcionais para Customização
    language_code: str = Field(
        "pt_BR", description="Código de idioma do template (ex: pt_BR, en, es)."
    )
    language_policy: str = Field(
        "deterministic", description="Política de idioma do template."
    )


# --- Endpoint Principal ---


@app.post("/disparo-e-redirecionamento", status_code=202, tags=["BLiP"])
async def disparo_e_redirecionamento(data: BlipRedirecionamento):
    """
    Executa 3 requisições sequenciais no BLiP:
    1. Dispara o Template de Mensagem Ativa usando o roteador selecionado.
    2. Redireciona o Master-State para o Bot 2.
    3. Redireciona o User-State para o Bloco específico dentro do Bot 2.
    """

    # 1. SELEÇÃO DO TOKEN
    router_key = data.router.lower()
    try:
        selected_token = ROUTER_TOKENS_MAP[router_key]
    except KeyError:
        # Se o valor do campo 'router' não estiver no mapa, retorna erro
        raise HTTPException(
            status_code=400,
            detail=f"Router '{data.router}' inválido. Use um dos seguintes: {list(ROUTER_TOKENS_MAP.keys())}",
        )

    # Configura o Header de Autorização DINAMICAMENTE
    authorization_header = {
        "Authorization": selected_token,
        "Content-Type": "application/json",
    }

    contact_address = f"{data.to_phone_number}@wa.gw.msging.net"
    command_results = []

    async with httpx.AsyncClient(
        base_url=BLIP_BASE_URL,
        headers=authorization_header,
        timeout=10,  # Usando o header dinâmico
    ) as client:

        # 1. DISPARO DO TEMPLATE (/messages)
        message_body = {
            "id": str(uuid.uuid4()),
            "to": contact_address,
            "type": "application/json",
            "content": {
                "type": "template",
                "template": {
                    "name": data.template_name,
                    "language": {
                        "code": data.language_code,
                        "policy": data.language_policy,
                    },
                },
            },
        }

        try:
            response_msg = await client.post("/messages", json=message_body)
            response_msg.raise_for_status()
            command_results.append({"step": "Disparo Template", "status": "Sucesso"})
        except httpx.HTTPStatusError as e:
            raise HTTPException(
                status_code=500,
                detail=f"Erro ao disparar template (Router: {data.router}): {e.response.text}",
            )

        # 2. REDIRECIONAR MASTER-STATE (/commands) - CORREÇÃO APLICADA (POSTMASTER BUILDER)
        # Mudar o bot principal para o Bot 2
        command_master_state = {
            "id": str(uuid.uuid4()),
            # Usando postmaster@builder.msging.net para manipular Master-State
            "to": "postmaster@builder.msging.net",
            "method": "set",
            "uri": f"/contexts/{contact_address}/Master-State",
            "type": "text/plain",
            "resource": data.resource_bot_2_id,
        }

        try:
            response_master = await client.post("/commands", json=command_master_state)
            response_master.raise_for_status()
            command_results.append(
                {"step": "Master-State (Redirecionamento Bot)", "status": "Sucesso"}
            )
        except httpx.HTTPStatusError as e:
            command_results.append(
                {
                    "step": "Master-State (Redirecionamento Bot)",
                    "status": "FALHA",
                    "detail": e.response.text,
                }
            )
            return {
                "status": "partial_success",
                "message": f"Template disparado com {data.router}, mas FALHA ao redirecionar Master-State. Contato pode cair no bot errado.",
                "command_results": command_results,
            }

        # 3. REDIRECIONAR USER-STATE (/commands) - CORREÇÃO APLICADA (POSTMASTER BUILDER)
        # Mudar o bloco para o bloco específico do Bot 2
        command_user_state = {
            "id": str(uuid.uuid4()),
            # Usando postmaster@builder.msging.net para manipular User-State
            "to": "postmaster@builder.msging.net",
            "method": "set",
            "uri": f"/contexts/{contact_address}/stateid@{data.flow_id}",
            "type": "text/plain",
            "resource": data.block_id,
        }

        try:
            response_user = await client.post("/commands", json=command_user_state)
            response_user.raise_for_status()
            command_results.append(
                {"step": "User-State (Redirecionamento Bloco)", "status": "Sucesso"}
            )
        except httpx.HTTPStatusError as e:
            command_results.append(
                {
                    "step": "User-State (Redirecionamento Bloco)",
                    "status": "FALHA",
                    "detail": e.response.text,
                }
            )

        # Sucesso Completo
        return {
            "status": "success",
            "message": "Template disparado e contato redirecionado para o Bot 2 e Bloco específico com sucesso.",
            "used_router": router_key,
            "command_results": command_results,
            "details": {
                "contact_address": contact_address,
                "template_name": data.template_name,
                "bot_redirecionado": data.resource_bot_2_id,
                "bloco_destino": data.block_id,
            },
        }

