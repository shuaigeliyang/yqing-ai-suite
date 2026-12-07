package com.yqing.notify;

import com.yqing.entity.AlertRecord;

/**
 * 告警通知渠道抽象（渠道可插拔）。
 *
 * 纪律：告警落库永远先行，推送是「尽力而为」的副作用——
 * 任何渠道抛异常都不得阻断日报生成，也不得阻断其他渠道。
 */
public interface NotifyChannel {

    /** 渠道名（webhook / email / wecom ...），用于日志与状态排查。 */
    String name();

    /** 推送单条告警；返回是否送达。实现内部不要吞掉异常以外的副作用。 */
    boolean send(AlertRecord alert);
}
