import type { SendInput } from './thread'

/** Hands the first message from the new-chat page to the thread page once the chat exists. */
const pending = new Map<string, SendInput>()

export function setPending(chatId: string, input: SendInput): void {
  pending.set(chatId, input)
}

export function takePending(chatId: string): SendInput | undefined {
  const input = pending.get(chatId)
  pending.delete(chatId)
  return input
}

export function hasPending(chatId: string): boolean {
  return pending.has(chatId)
}
