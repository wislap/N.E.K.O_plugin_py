import { request } from './http/client';
import { toMarketPlugin } from './mappers';
import type { PaginatedResponse, Plugin, PublicAuthor } from './types';

export const authorsApi = {
  get(authorId: number) {
    return request<PublicAuthor>(`/authors/${authorId}`);
  },

  async plugins(authorId: number, page = 1) {
    const data = await request<PaginatedResponse<Plugin>>(
      `/authors/${authorId}/plugins?page=${page}&page_size=20`,
    );
    return {
      ...data,
      items: data.items.map(toMarketPlugin),
    };
  },
};
