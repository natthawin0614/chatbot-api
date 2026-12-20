export interface Source { where: string; verified?: boolean }
export interface Message {
  id: string; role: 'user' | 'bot'; text: string; time: string; status?: string;
  route?: string; program_filter?: string[]; state_filled?: string[];
  sources?: Source[]; images?: { url: string; caption: string }[];
  timing?: Record<string, number>; options?: string[]; used?: boolean;
}
