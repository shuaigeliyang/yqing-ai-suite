package com.yqing.notify;

import com.yqing.entity.AlertRecord;
import com.yqing.mapper.AlertRecordMapper;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;

import java.util.List;

/**
 * 告警分发：日报落库后逐渠道推送，并把 OPEN → SENT / FAILED 状态机落库。
 *
 * 单个渠道异常只记日志，不阻断其他渠道，也不回滚日报事务（告警已落库，推送失败可重试）。
 * 无渠道启用时（默认）本方法为空操作，行为与升级前一致。
 */
@Slf4j
@Service
public class NotifyDispatcher {

    private final List<NotifyChannel> channels;
    private final AlertRecordMapper alertMapper;

    public NotifyDispatcher(List<NotifyChannel> channels, AlertRecordMapper alertMapper) {
        this.channels = channels;
        this.alertMapper = alertMapper;
    }

    public void dispatch(List<AlertRecord> alerts) {
        if (channels.isEmpty() || alerts == null || alerts.isEmpty()) {
            return;
        }
        for (AlertRecord a : alerts) {
            boolean sent = false;
            for (NotifyChannel ch : channels) {
                try {
                    if (ch.send(a)) {
                        sent = true;
                    }
                } catch (Exception e) {
                    log.warn("[notify] 渠道 {} 异常（继续下一个渠道）: {}", ch.name(), e.getMessage());
                }
            }
            a.setStatus(sent ? "SENT" : "FAILED");
            try {
                alertMapper.updateById(a);
            } catch (Exception e) {
                log.warn("[notify] 告警状态回写失败: {}", e.getMessage());
            }
        }
    }
}
