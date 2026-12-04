"""The two river-flow forecasters: LSTM and TCN. Same inputs, same outputs (flow for the next HORIZON days)."""
import torch
import torch.nn as nn


class LSTMForecaster(nn.Module):
    """Reads the 97-day sequence (90 days of history + 7 days of weather forecast) and predicts 7 daily flows."""
    def __init__(self, n_in, hidden=96, horizon=7, dropout=0.2):
        super().__init__()
        self.lstm = nn.LSTM(n_in, hidden, batch_first=True)
        self.drop = nn.Dropout(dropout)
        self.head = nn.Linear(hidden, horizon)

    def forward(self, x):
        h, _ = self.lstm(x)
        return self.head(self.drop(h[:, -1]))


class CausalBlock(nn.Module):
    def __init__(self, ch_in, ch, k, dil, dropout):
        super().__init__()
        self.pad = (k - 1) * dil
        self.c1 = nn.Conv1d(ch_in, ch, k, dilation=dil)
        self.c2 = nn.Conv1d(ch, ch, k, dilation=dil)
        self.act = nn.ReLU(); self.drop = nn.Dropout(dropout)
        self.res = nn.Conv1d(ch_in, ch, 1) if ch_in != ch else nn.Identity()

    def forward(self, x):                      # x: (B, C, T)
        y = self.drop(self.act(self.c1(nn.functional.pad(x, (self.pad, 0)))))
        y = self.drop(self.act(self.c2(nn.functional.pad(y, (self.pad, 0)))))
        return self.act(y + self.res(x))


class TCNForecaster(nn.Module):
    """Temporal Convolutional Network: stacked causal dilated convolutions (dilations 1..32, receptive field 127 days)."""
    def __init__(self, n_in, ch=64, k=3, dilations=(1, 2, 4, 8, 16, 32), horizon=7, dropout=0.2):
        super().__init__()
        layers, c = [], n_in
        for d in dilations:
            layers.append(CausalBlock(c, ch, k, d, dropout)); c = ch
        self.net = nn.Sequential(*layers)
        self.head = nn.Linear(ch, horizon)

    def forward(self, x):                      # x: (B, T, F)
        y = self.net(x.transpose(1, 2))
        return self.head(y[:, :, -1])


def make(kind, n_in, horizon=7):
    return LSTMForecaster(n_in, horizon=horizon) if kind == "lstm" else TCNForecaster(n_in, horizon=horizon)
