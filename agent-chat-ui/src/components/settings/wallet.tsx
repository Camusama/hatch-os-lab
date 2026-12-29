"use client";

import { Card, Row } from "./parts";

export function WalletSection() {
  return (
    <div>
      <Card title="代付规矩（你 2026-12-09 定的）">
        <p className="text-sm">
          付款前先让我选卡。不设默认卡，先列可选卡、你选定后再付；
          所给卡与你的选择不符时停下说明，不得悄悄替换。Shop Pay 已断开。
        </p>
      </Card>
      <Card title="三卡分工（无卡号，只记分工）">
        <Row
          label="Amex BCE"
          value="网购 / 超市 / 加油 3%"
        />
        <Row
          label="Freedom Unlimited"
          value="餐厅 / 药店 3%，兜底 1.5%，Costco 只能刷它"
        />
        <Row
          label="Choice Rewards"
          value="出国卡，无境外交易费"
        />
      </Card>
      <p className="text-muted-foreground text-sm">
        这里不会真的付款，只记着你定的规矩。
      </p>
    </div>
  );
}
