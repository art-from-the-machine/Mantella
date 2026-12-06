import src.utils as utils
import logging
from openai import AsyncOpenAI
from src.config.config_loader import ConfigLoader
from src.llm.image_client import ImageClient
from src.llm.client_base import ClientBase

class SummaryLLMCLient(ClientBase):
    '''LLM class to handle NPC responses
    '''
    @utils.time_it
    def __init__(self, config: ConfigLoader, secret_key_file: str, image_secret_key_file: str) -> None:
        from src.llm.key_file_resolver import key_file_resolver
        secret_key_files = key_file_resolver.get_key_files_for_service(config.summary_llm_api, secret_key_file)
        from src.llm import player2
        super().__init__(config.summary_llm_api, config.summary_llm, config.summary_llm_params, config.summary_custom_token_count, secret_key_files, response_timeout=config.llm_response_timeout,
                         player2_feature=player2.SUMMARIES)
        self._startup_async_client: AsyncOpenAI | None = self.generate_async_client() # initialize first client in advance of sending first LLM request to save time
